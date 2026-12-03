# First-time setup for Pharma CI Monitor.
# Downloads a private copy of Python into the "runtime" folder. No admin rights needed,
# nothing is installed system-wide.
$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

$root = $env:CIMON_ROOT.TrimEnd('\')
$rt   = Join-Path $root 'runtime'
$py   = Join-Path $rt 'python'
$ver  = '3.12.7'
New-Item -ItemType Directory -Force -Path $py | Out-Null

$wc = New-Object System.Net.WebClient
try {
  $wc.Proxy = [System.Net.WebRequest]::DefaultWebProxy
  $wc.Proxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials
} catch {}

function Fail($msg) {
  Write-Host ""
  Write-Host "SETUP STOPPED: $msg" -ForegroundColor Red
  Write-Host "If your company blocks downloads from python.org or pypi.org, ask IT to allow them,"
  Write-Host "or run this on a network without restrictions once. Then start the tool again."
  exit 1
}

try {
  Write-Host "Step 1 of 3: downloading Python $ver (about 11 MB)..."
  $zip = Join-Path $rt 'python.zip'
  $wc.DownloadFile("https://www.python.org/ftp/python/$ver/python-$ver-embed-amd64.zip", $zip)
  Expand-Archive -Path $zip -DestinationPath $py -Force
  Remove-Item $zip -Force
  $pth = Get-ChildItem $py -Filter 'python*._pth' | Select-Object -First 1
  (Get-Content $pth.FullName) -replace '^#\s*import site', 'import site' | Set-Content $pth.FullName -Encoding ASCII
} catch { Fail "could not download Python ($($_.Exception.Message))" }

$pyexe = Join-Path $py 'python.exe'
$trust = @('--trusted-host','pypi.org','--trusted-host','files.pythonhosted.org','--trusted-host','pypi.python.org')

try {
  Write-Host "Step 2 of 3: downloading the package installer..."
  $gp = Join-Path $rt 'get-pip.py'
  $wc.DownloadFile('https://bootstrap.pypa.io/get-pip.py', $gp)
  & $pyexe $gp --no-warn-script-location @trust
  if ($LASTEXITCODE -ne 0) { Fail "the package installer did not install" }
  Remove-Item $gp -Force
} catch { Fail "could not download the package installer ($($_.Exception.Message))" }

Write-Host "Step 3 of 3: installing the tool's parts..."
& $pyexe -m pip install --no-warn-script-location @trust -r (Join-Path $root 'app\requirements.txt')
if ($LASTEXITCODE -ne 0) { Fail "could not install the tool's parts" }

Set-Content -Path (Join-Path $rt 'ready.txt') -Value "setup complete $(Get-Date)"
Write-Host "Setup complete." -ForegroundColor Green
