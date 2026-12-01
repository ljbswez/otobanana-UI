param(
    [string]$Adb = "adb",
    [Parameter(Mandatory = $true)][string]$DeviceId
)
$ErrorActionPreference = "Stop"
# Public synthetic parameters only. These queries resolve intents; no browser,
# page, account or OAuth request is opened.
$base = "https://otobanana.com/general/auth/google/"
$cases = @(
    @{ Name = "App code first"; Url = "${base}?code=public-test&state=otobanana_app_public-test"; App = $true },
    @{ Name = "App state first"; Url = "${base}?state=otobanana_app_public-test&code=public-test"; App = $true },
    @{ Name = "App cancellation"; Url = "${base}?error=access_denied&state=otobanana_app_public-test"; App = $true },
    @{ Name = "App provider error"; Url = "${base}?error=access_denied&error_description=public-test&state=otobanana_app_public-test"; App = $true },
    @{ Name = "Website callback"; Url = "${base}?code=public-test&state=website-public-test"; App = $false },
    @{ Name = "Bare website callback"; Url = $base; App = $false },
    @{ Name = "Website home"; Url = "https://otobanana.com/general"; App = $false },
    @{ Name = "Wrong host"; Url = "https://otobanana.com.example.com/general/auth/google/?code=public-test&state=otobanana_app_public-test"; App = $false },
    @{ Name = "Wrong path"; Url = "https://otobanana.com/general/auth/signin?code=public-test&state=otobanana_app_public-test"; App = $false }
)
foreach ($case in $cases) {
    $remote = "cmd package query-activities --brief -a android.intent.action.VIEW -c android.intent.category.BROWSABLE -d '$($case.Url)'"
    $rows = & $Adb -s $DeviceId shell $remote
    if ($LASTEXITCODE -ne 0) { throw "Android resolver query failed" }
    $eligible = [bool]($rows | Select-String -SimpleMatch "com.otobanana.app/")
    if ($eligible -ne $case.App) { throw "Incorrect callback handler match: $($case.Name)" }
    Write-Output "PASS: $($case.Name)"
}
