"""Android browser authorization with PKCE and a single-use encrypted pending grant.

Only the original public client's registered callback is supported. Android users
must explicitly associate that callback with this app in system settings.
"""
import base64
import hashlib
import os
import secrets
import threading
import time
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

import credential_store

CALLBACK = "https://otobanana.com/general/auth/google/"
AUTHORIZE = "https://auth.prod.otobanana.com/oauth2/authorize"
LIFETIME = 600
STATE_PREFIX = "otobanana_app_"
_lock = threading.RLock()
_status = {"phase": "idle", "ok": False, "message": "", "code": ""}


def status():
    with _lock:
        return dict(_status)


def _set_status(phase, ok, message, code=""):
    with _lock:
        _status.update(phase=phase, ok=ok, message=message, code=code)
    # Only fixed phase identifiers: never log callback URLs or exception data.
    print("[google-login] " + phase + (" / " + code if code else ""))


class LoginError(Exception):
    def __init__(self, message, code="invalid_callback"):
        super().__init__(message)
        self.code = code


def begin(credential_file):
    import preview
    verifier = secrets.token_urlsafe(48)
    state = STATE_PREFIX + secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    with _lock:
        credential_store.save(credential_file + ".oauth", {
            "state": state, "verifier": verifier, "expires": time.time() + LIFETIME,
            "client_id": preview._AWS_CLIENT_ID, "redirect_uri": CALLBACK,
            "challenge": challenge,
        })
        _set_status("waiting", False, "等待浏览器授权；若浏览器已有登录会话，可能无需再次输入密码。")
    return AUTHORIZE + "?" + urlencode({
        "identity_provider": "Google", "response_type": "code",
        "client_id": preview._AWS_CLIENT_ID, "redirect_uri": CALLBACK,
        "state": state, "scope": "email openid profile aws.cognito.signin.user.admin",
        "code_challenge_method": "S256", "code_challenge": challenge,
    })


def _consume(uri, credential_file):
    if not isinstance(uri, str) or len(uri) > 16384:
        raise LoginError("登录回调无效，请重新登录")
    parsed = urlsplit(uri)
    if (parsed.scheme != "https" or parsed.netloc != "otobanana.com"
            or parsed.path != "/general/auth/google/" or parsed.fragment):
        raise LoginError("登录回调地址不匹配")
    query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
    if any(len(query.get(key, [])) > 1 for key in ("state", "code", "error")):
        raise LoginError("登录回调参数无效")
    state = query.get("state", [""])[0]
    if not query.get("code", [""])[0] and not query.get("error", [""])[0]:
        raise LoginError("未收到授权码，浏览器授权尚未完成；请返回浏览器继续登录。", "code_missing")
    path = credential_file + ".oauth"
    with _lock:
        try:
            pending = credential_store.load(path)
        except Exception:
            raise LoginError("没有待完成的登录，请从 App 的 Google 登录按钮重新开始", "pending_missing") from None
        if not state or not secrets.compare_digest(state, pending.get("state", "")):
            message = ("这是另一轮 App 授权的回调，请关闭旧授权页后从 App 重新发起登录。"
                       if state.startswith(STATE_PREFIX) else
                       "这是浏览器原站发起的登录，未关联 App；请先在浏览器完成，再回 App 发起授权。")
            raise LoginError(message, "state_mismatch")
        if time.time() >= pending.get("expires", 0):
            os.remove(path)
            raise LoginError("登录已超时，请重新登录", "expired")
        verifier = pending.get("verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        if not secrets.compare_digest(challenge, pending.get("challenge", challenge)):
            raise LoginError("本次登录的 PKCE 参数不一致，请重新发起登录", "pkce_local_mismatch")
        if pending.get("redirect_uri", CALLBACK) != CALLBACK:
            raise LoginError("本次登录的回调配置已变化，请重新发起登录", "redirect_local_mismatch")
        # Consume before any network operation, including a provider's denial.
        os.remove(path)
    if query.get("error"):
        raise LoginError("Google 授权未完成或已取消，请重新登录", "provider_denied")
    code = query.get("code", [""])[0]
    if not code:
        raise LoginError("未收到授权码，浏览器授权尚未完成，请重新登录", "code_missing")
    return code, pending


def finish(uri, credential_file):
    """Return only a display result to Java, never tokens or exception details."""
    phase = "callback"
    try:
        code, pending = _consume(uri, credential_file)
        verifier = pending["verifier"]
        import preview
        phase = "token"
        _set_status(phase, False, "已收到授权回调，正在验证登录…")
        tokens = preview._request_oauth_token({
            "grant_type": "authorization_code", "client_id": pending.get("client_id", preview._AWS_CLIENT_ID),
            "redirect_uri": pending.get("redirect_uri", CALLBACK), "code": code, "code_verifier": verifier,
        })
        access = tokens.get("access_token")
        refresh = tokens.get("refresh_token")
        if not isinstance(access, str) or not access or not isinstance(refresh, str) or not refresh:
            raise LoginError("未获得完整登录凭证，请重新授权")
        headers = {**preview.dl.HEADERS, "authorization": access}
        # Mirror the official callback's account initialization, then obtain the
        # site's user UUID (not the Google identity or an unverified JWT claim).
        phase = "site"
        response = preview.dl.SESSION.post(preview.API_BASE + "/api/googleSignin",
                params={"AccessToken": access}, headers=headers,
                timeout=preview.dl.TIMEOUT, allow_redirects=False)
        if response.status_code not in (200, 201, 204):
            raise LoginError("原站账号登录未完成，请重试；首次注册请先在原站完成资料设置", "site_rejected")
        phase = "profile"
        response = preview.dl.SESSION.get(preview.API_BASE + "/api/settings",
                headers=headers, timeout=preview.dl.TIMEOUT, allow_redirects=False)
        if response.status_code != 200:
            raise LoginError("无法读取原站账号资料，请重新登录", "profile_rejected")
        settings = response.json()
        try:
            user_id = str(uuid.UUID(settings.get("username", "")))
        except (ValueError, TypeError, AttributeError):
            raise LoginError("原站未返回有效主页 UUID，请先在原站完成账号资料设置", "profile_invalid") from None
        expires = int(tokens.get("expires_in", 3600))
        if expires <= 60:
            raise LoginError("登录凭证已失效，请重新授权")
        phase = "storage"
        with preview._auth_lock:
            original = preview._credential.copy()
            preview._credential.update({"refresh_token": refresh, "code_verifier": verifier,
                    "access_token": access, "access_expires_at": time.time() + expires - 60,
                    "user_id": user_id})
            if not preview._save_credential():
                preview._credential.update(original)
                preview._apply_auth()
                raise LoginError("无法加密保存登录状态，请检查手机存储空间后重试", "storage_failed")
            preview._apply_auth()
        _set_status("success", True, "Google 登录成功，登录状态已加密保存。")
        return {"ok": True, "message": "Google 登录成功", "code": "success"}
    except LoginError as error:
        # Never exchange an unrelated code or replace our pending login.
        phase = "waiting" if error.code in {"state_mismatch", "pending_missing"} else "failed"
        _set_status(phase, False, str(error), error.code)
        return {"ok": False, "message": str(error), "code": error.code}
    except Exception as error:
        # Do not echo error text: requests exceptions may contain token URLs.
        response = getattr(error, "response", None)
        http_status = getattr(response, "status_code", None)
        detail = ""
        if isinstance(http_status, int) and 100 <= http_status <= 599:
            detail = "（HTTP " + str(http_status) + "）"
        oauth_error = getattr(error, "oauth_error", "")
        oauth_reason = getattr(error, "oauth_reason", "")
        if oauth_reason == "redirect_mismatch":
            message = "Google 登录失败：认证服务器拒绝回调地址（invalid_redirect），请重新发起登录。"
        elif oauth_reason == "pkce_rejected":
            message = "Google 登录失败：认证服务器拒绝本次 PKCE 校验，请重新发起登录。"
        elif oauth_error == "invalid_grant":
            message = "Google 登录失败：授权码不可用（invalid_grant），可能已被使用或过期；原站网页提前处理回调也可能造成此错误。"
        else:
            message = ""
        labels = {"callback": "回调校验", "token": "授权码兑换", "site": "原站账号登录",
                  "profile": "主页资料读取", "storage": "凭证加密保存"}
        if not message:
            suffix = " / " + oauth_error if oauth_error in {"invalid_request", "invalid_client", "unauthorized_client",
                    "unsupported_grant_type", "invalid_scope", "server_error", "temporarily_unavailable"} else ""
            message = "Google 登录失败：" + labels[phase] + detail + suffix + "，请重新授权。"
        safe_code = oauth_error if oauth_error in {"invalid_request", "invalid_client", "invalid_grant", "unauthorized_client",
                    "unsupported_grant_type", "invalid_scope", "server_error", "temporarily_unavailable"} else ""
        _set_status("failed", False, message, phase + "_failed" + ("_" + safe_code if safe_code else ""))
        return {"ok": False, "message": message, "code": phase + "_failed"}
