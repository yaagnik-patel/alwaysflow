param(
    [string]$NewName = "alwaysflow"
)

$ErrorActionPreference = "Stop"
$currentDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$parentDir = Split-Path -Parent $currentDir
$targetDir = Join-Path $parentDir $NewName

if ($currentDir -eq $targetDir) {
    Write-Output "Already named $NewName ($targetDir)"
    exit 0
}
if (Test-Path $targetDir) {
    Write-Error "Target folder already exists: $targetDir"
    exit 1
}

Get-Process -Name electron -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 400

Write-Output "Renaming $currentDir -> $targetDir ..."
Rename-Item -Path $currentDir -NewName $NewName

# Update Desktop and Start Menu AlwaysFlow.lnk shortcuts automatically
$sh = New-Object -ComObject WScript.Shell
$cmdTarget = Join-Path $targetDir "alwaysflow.cmd"
$icoTarget = Join-Path $targetDir "assets\alwaysflow.ico"
foreach ($lnkPath in @(
    "$env:USERPROFILE\Desktop\AlwaysFlow.lnk",
    "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\AlwaysFlow.lnk"
)) {
    if (Test-Path $lnkPath) {
        $sc = $sh.CreateShortcut($lnkPath)
        $sc.TargetPath = $cmdTarget
        $sc.WorkingDirectory = $targetDir
        if (Test-Path $icoTarget) { $sc.IconLocation = "$icoTarget,0" }
        $sc.Save()
        Write-Output "Updated shortcut: $lnkPath"
    }
}

Write-Output "Done! Reopen your editor/terminal at $targetDir and launch $cmdTarget"
