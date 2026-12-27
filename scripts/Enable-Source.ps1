param(
  [string]$Repository = (Split-Path -Parent $PSScriptRoot),
  [string]$Root = (Join-Path $env:LOCALAPPDATA 'EMRG Liflex'),
  [string]$Desktop = [Environment]::GetFolderPath('DesktopDirectory')
)
$ErrorActionPreference='Stop'
$repo=(Resolve-Path -LiteralPath $Repository).Path
$Root=[IO.Path]::GetFullPath($Root)
if ($Root.StartsWith($repo+'\',[StringComparison]::OrdinalIgnoreCase)) {throw 'Use a profile outside Git'}
if(Test-Path -LiteralPath $Root){throw "Profile already exists at $Root"}
$link=Join-Path $Desktop 'EMRG Liflex.lnk'
if(Test-Path -LiteralPath $link){throw "Shortcut already exists at $link"}
$head=git -C $repo rev-parse HEAD
if($LASTEXITCODE -or $head -notmatch '^[a-f0-9]{40}$'){throw "Git checkout required"}
$gui=Join-Path $repo 'emrg\gui'
$python=Join-Path $repo '.venv\Scripts\python.exe'
$pythonw=Join-Path $repo '.venv\Scripts\pythonw.exe'
$launcher=Join-Path $Root 'launch.py'
foreach($p in @($python,$pythonw,"$gui\node_modules\electron\dist\electron.exe",
                "$gui\renderer\node_modules\vite\package.json","$gui\renderer\src\index.html")){
  if(!(Test-Path -LiteralPath $p)){throw "Missing dependency or source file $p"}
}
# Snapshot the bootstrap shipped with this installer.
$bootstrap=Join-Path (Split-Path -Parent $PSScriptRoot) 'bootstrap'
$stable=@{}
foreach($name in @('launch.py','authority.py','owner_client.py')){
  $stable[$name]=[IO.File]::ReadAllBytes((Join-Path $bootstrap $name))
}
$null=New-Item -ItemType Directory -Path $Root
foreach($name in $stable.Keys){
  [IO.File]::WriteAllBytes((Join-Path $Root $name),$stable[$name])
}
& $python -I -B -S -c "import runpy,sys; runpy.run_path(sys.argv[1])['stable_authority']()" $launcher
if($LASTEXITCODE){throw 'Stable bootstrap check failed'}
$cfg=@{node=(Get-Command node.exe -ErrorAction Stop).Source;format=1;source=$true;initial=$head;repo=$repo;python=$python;gui=$gui;launcher=$launcher}
$key=New-Object byte[] 32
$rng=[Security.Cryptography.RandomNumberGenerator]::Create()
try{$rng.GetBytes($key)}finally{$rng.Dispose()}
[IO.File]::WriteAllBytes("$Root\control.key",$key)
[IO.File]::WriteAllText("$Root\install.json",($cfg|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
$arguments='-I -B -S "'+$launcher+'" gui "'+$Root+'"'
& "$PSScriptRoot/Write-ForkShortcut.ps1" -Link $link -Target $pythonw `
  -WorkingDirectory $Root -Arguments $arguments -Description 'EMRG Liflex · Git'
Write-Output $link
