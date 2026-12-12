# Build standalone Windows HisobchiPrintAgent.exe (zero Python required on target shop PC)
$ErrorActionPreference = "Stop"
$Py = "C:\Users\user\AppData\Local\Python\pythoncore-3.14-64\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

& $Py -m pip install -q pyinstaller pystray Pillow
& $Py -m PyInstaller --noconfirm --onefile --windowed `
    --name "HisobchiPrintAgent" `
    --distpath "$PSScriptRoot\..\dist" `
    --workpath "$env:TEMP\hisobchi_print_agent_build" `
    --specpath "$env:TEMP\hisobchi_print_agent_build" `
    "$PSScriptRoot\hisobchi_print_agent.py"

Write-Host "Built: $PSScriptRoot\..\dist\HisobchiPrintAgent.exe"
