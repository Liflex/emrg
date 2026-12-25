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
$null=New-Item -ItemType Directory -Path $Root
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
& $python -I -B -c "import sys; sys.path.insert(0,sys.argv[1]); import emrg.fork.instance" $tree
if($LASTEXITCODE){throw "Controller check failed"}
if(git -C $tree status --porcelain --untracked-files=no){throw "Tracked files changed during preparation"}
Copy-Item -LiteralPath "$tree\bootstrap\launch.py" -Destination "$Root\launch.py"
$key=New-Object byte[] 32
$rng=[Security.Cryptography.RandomNumberGenerator]::Create()
try{$rng.GetBytes($key)}finally{$rng.Dispose()}
[IO.File]::WriteAllBytes("$Root\control.key",$key)
$cfg=@{format=1;initial=$Commit;repo=$tree;python=$python;gui=$gui}
[IO.File]::WriteAllText("$Root\preparing.json",($cfg|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
& $python -I -B -c "import json,sys;from pathlib import Path;p=Path(sys.argv[1]);sys.path.insert(0,str(p));from launch import seal;c=json.loads((p/'preparing.json').read_text(encoding='utf8'));c['seal']=seal(p,c);(p/'install.json').write_text(json.dumps(c),encoding='utf8')" $Root
if($LASTEXITCODE){throw "Installation seal failed"}
Write-Output "Prepared $Commit in $Root"
