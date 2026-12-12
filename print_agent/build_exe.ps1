param(
    [switch]$Deploy = $false
)
# Build compact standalone Windows HisobchiPrintAgent.exe + SHA-256 version manifest
$ErrorActionPreference = "Stop"
$Py = "C:\Users\user\AppData\Local\Python\pythoncore-3.14-64\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

$RootDir = (Resolve-Path "$PSScriptRoot\..").Path
$AgentPy = "$PSScriptRoot\hisobchi_print_agent.py"
$DistDir = "$RootDir\dist"
New-Item -ItemType Directory -Force -Path $DistDir | Out-Null

# Extract AGENT_VERSION from hisobchi_print_agent.py
$Src = Get-Content $AgentPy -Raw
$Ver = "1.2.0"
if ($Src -match 'AGENT_VERSION\s*=\s*"([^"]+)"') { $Ver = $Matches[1] }

& $Py -m pip install -q pyinstaller pystray Pillow
& $Py -m PyInstaller --noconfirm --onefile --windowed `
    --name "HisobchiPrintAgent" `
    --exclude-module numpy `
    --exclude-module matplotlib `
    --exclude-module pandas `
    --exclude-module scipy `
    --exclude-module pytest `
    --distpath "$DistDir" `
    --workpath "$env:TEMP\hisobchi_print_agent_build" `
    --specpath "$env:TEMP\hisobchi_print_agent_build" `
    "$AgentPy"

$ExePath = "$DistDir\HisobchiPrintAgent.exe"
$Hash = (Get-FileHash -Algorithm SHA256 -Path $ExePath).Hash.ToLower()
$Size = (Get-Item $ExePath).Length
$BuiltAt = (Get-Date).ToString("yyyy-MM-dd HH:mm")

$Manifest = @{
    version    = $Ver
    sha256     = $Hash
    size_bytes = $Size
    built_at   = $BuiltAt
} | ConvertTo-Json
$ManifestPath = "$DistDir\print_agent_version.json"
Set-Content -Path $ManifestPath -Value $Manifest -Encoding UTF8

$SizeMb = [math]::Round($Size / 1MB, 2)
Write-Host "Built: $ExePath (v$Ver, $SizeMb MB, sha256=$($Hash.Substring(0,12))...)"

if ($Deploy) {
    $Target = (Get-Content "$RootDir\.deploy_target" -TotalCount 1).Trim()
    scp -i "$env:USERPROFILE\.ssh\hisobchi_ci_deploy" -o BatchMode=yes $ManifestPath $ExePath $Target
    Write-Host "Deployed HisobchiPrintAgent.exe v$Ver + manifest to server!"
}
