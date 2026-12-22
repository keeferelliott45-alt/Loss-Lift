# Opens the LossLift account demo on Windows, from any folder. It fetches a copy
# into your home folder the first time, and installs only demo/requirements.txt,
# into that copy. Windows PowerShell 5.1 or newer; Python 3.11 or newer.
function Start-LossLiftDemo {
    $ErrorActionPreference = 'Stop'
    $branch = 'claude/losslift-account-demo'
    $home_ = Join-Path $HOME 'losslift-demo'

    $python = $null
    foreach ($try in @(@('py', '-3'), @('python'), @('python3'))) {
        if (-not (Get-Command $try[0] -ErrorAction SilentlyContinue)) { continue }
        $rest = @($try | Select-Object -Skip 1)
        try { $ok = & $try[0] @rest -c 'import sys; print(sys.version_info >= (3, 11))' } catch { continue }
        if ("$ok".Trim() -eq 'True') { $python = $try; break }
    }
    if (-not $python) {
        Write-Host 'LossLift needs Python 3.11 or newer. Get it from python.org, then run this line again.'
        return
    }

    if (-not (Test-Path (Join-Path $home_ 'ui'))) {
        Write-Host 'Getting LossLift...'
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = 'SilentlyContinue'
        $box = Join-Path ([IO.Path]::GetTempPath()) ('losslift-' + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $box | Out-Null
        $zip = Join-Path $box 'losslift.zip'
        Invoke-WebRequest -UseBasicParsing -OutFile $zip "https://github.com/keeferelliott45-alt/Loss-Lift/archive/refs/heads/$branch.zip"
        Expand-Archive -Path $zip -DestinationPath $box
        $copy = Get-ChildItem $box -Directory | Select-Object -First 1
        New-Item -ItemType Directory -Force -Path $home_ | Out-Null
        Copy-Item -Path (Join-Path $copy.FullName '*') -Destination $home_ -Recurse -Force
    }

    Push-Location $home_
    try {
        $mine = Join-Path $home_ '.venv\Scripts\python.exe'
        if (-not (Test-Path $mine)) {
            $rest = @($python | Select-Object -Skip 1)
            & $python[0] @rest -m venv .venv
        }
        Write-Host 'Installing what it needs (about a minute the first time)...'
        & $mine -m pip install -q --disable-pip-version-check -r demo\requirements.txt
        if ($LASTEXITCODE -ne 0) { Write-Host 'The install did not finish. Check the connection and run this line again.'; return }
        & $mine -m ui --sample
    } finally { Pop-Location }
}
Start-LossLiftDemo
