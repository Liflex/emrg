param(
  [Parameter(Mandatory)][string]$Repository,
  [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{40}$')][string]$Commit,
  [string]$Root = (Join-Path $env:LOCALAPPDATA 'EMRG Liflex')
)
$ErrorActionPreference='Stop'
$Root=[IO.Path]::GetFullPath($Root)
if(Test-Path -LiteralPath $Root){throw "Choose a new installation directory"}
$repo=(Resolve-Path -LiteralPath $Repository).Path
if($Root.StartsWith($repo+'\',[StringComparison]::OrdinalIgnoreCase)){throw "Install outside Git"}
if((git -C $repo rev-parse --verify "$Commit^{commit}") -ne $Commit){throw "Unknown version"}
# Snapshot the bootstrap shipped with this installer before creating the worktree.
$bootstrap=Join-Path (Split-Path -Parent $PSScriptRoot) 'bootstrap'
$stable=@{}
foreach($name in @('launch.py','authority.py','owner_client.py')){
  $stable[$name]=[IO.File]::ReadAllBytes((Join-Path $bootstrap $name))
}
$null=New-Item -ItemType Directory -Path $Root
foreach($name in $stable.Keys){
  [IO.File]::WriteAllBytes((Join-Path $Root $name),$stable[$name])
}
$launcher=Join-Path $Root 'launch.py'
$tree=Join-Path $Root 'source'
git -C $repo -c core.hooksPath=NUL worktree add --detach $tree $Commit
if($LASTEXITCODE){throw "Unable to prepare worktree"}
$gui=Join-Path $tree 'emrg\gui'
$previous=$env:UV_PROJECT_ENVIRONMENT
try {
  $env:UV_PROJECT_ENVIRONMENT=Join-Path $Root 'venv'
  uv sync --project $tree --frozen --no-install-project
  if($LASTEXITCODE){throw "Python dependencies failed"}
  foreach($dir in @($gui,(Join-Path $gui 'renderer'))){
    npm.cmd --prefix $dir ci --no-fund --no-audit
    if($LASTEXITCODE){throw "Node dependencies failed"}
  }
  npm.cmd --prefix (Join-Path $gui 'renderer') run build
  if($LASTEXITCODE){throw "Build failed"}
} finally {
  $env:UV_PROJECT_ENVIRONMENT=$previous
}
$python=Join-Path $Root 'venv\Scripts\python.exe'
foreach($p in @($python,"$gui\node_modules\electron\dist\electron.exe","$gui\renderer\dist\index.html")){
  if(!(Test-Path -LiteralPath $p)){throw "Missing $p"}
}
$changes=git --no-optional-locks -C $tree -c core.fsmonitor=false status --porcelain --untracked-files=no
if($LASTEXITCODE -or $changes){throw "Tracked files changed during preparation"}
foreach($name in $stable.Keys){
  $path=Join-Path $Root $name
  $file=Get-Item -LiteralPath $path -ErrorAction SilentlyContinue
  if(!$file -or $file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
     [Convert]::ToBase64String([IO.File]::ReadAllBytes($path)) -cne [Convert]::ToBase64String($stable[$name])){
    throw "Stable bootstrap changed during preparation: $name"
  }
}
$key=New-Object byte[] 32
$rng=[Security.Cryptography.RandomNumberGenerator]::Create()
try{$rng.GetBytes($key)}finally{$rng.Dispose()}
[IO.File]::WriteAllBytes("$Root\control.key",$key)
$cfg=@{format=1;initial=$Commit;repo=$tree;python=$python;gui=$gui;launcher=$launcher}
[IO.File]::WriteAllText("$Root\preparing.json",($cfg|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
$sealInstall=@'
import json
import runpy
import sys
from pathlib import Path

root = Path(sys.argv[1])
bootstrap = runpy.run_path(str(root / 'launch.py'))
bootstrap['stable_authority']()
config = json.loads((root / 'preparing.json').read_text(encoding='utf8'))
config['seal'] = bootstrap['seal'](root, config)
(root / 'install.json').write_text(json.dumps(config), encoding='utf8')
'@
& $python -I -B -S -c $sealInstall $Root
if($LASTEXITCODE){throw "Installation seal failed"}
Write-Output "Prepared $Commit in $Root"
