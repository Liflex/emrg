param(
  [string]$Root = (Join-Path $env:LOCALAPPDATA 'EMRG Liflex'),
  [string]$Desktop = [Environment]::GetFolderPath('DesktopDirectory')
)
$ErrorActionPreference='Stop'
$Root=(Resolve-Path -LiteralPath $Root).Path
$target=Join-Path $Root 'venv\Scripts\pythonw.exe'
$launch=Join-Path $Root 'launch.py'
$link=Join-Path $Desktop 'EMRG Liflex.lnk'
if(Test-Path -LiteralPath $link){throw 'Shortcut already exists'}
if(!(Test-Path -LiteralPath $target) -or !(Test-Path -LiteralPath $launch) -or
   (Get-Content "$Root\install.json" -Raw -Encoding utf8|ConvertFrom-Json).format -ne 1){
  throw 'Prepare the fork first'
}
$arguments='-I -B "'+$launch+'" gui'
& "$PSScriptRoot/Write-ForkShortcut.ps1" -Link $link -Target $target `
  -WorkingDirectory $Root -Arguments $arguments -Description 'EMRG Liflex'
Write-Output $link
