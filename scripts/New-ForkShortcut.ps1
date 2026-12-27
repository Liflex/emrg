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
foreach($path in @($target,$launch,"$Root\authority.py","$Root\owner_client.py","$Root\install.json")){
  if(!(Test-Path -LiteralPath $path -PathType Leaf)){throw 'Prepare the fork first'}
}
$cfg=Get-Content "$Root\install.json" -Raw -Encoding utf8 | ConvertFrom-Json
if($cfg.format -ne 1 -or $cfg.launcher -ne $launch){
  throw 'Prepare the fork first'
}
$arguments='-I -B -S "'+$launch+'" gui'
& "$PSScriptRoot/Write-ForkShortcut.ps1" -Link $link -Target $target `
  -WorkingDirectory $Root -Arguments $arguments -Description 'EMRG Liflex'
Write-Output $link
