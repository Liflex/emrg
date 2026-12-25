param(
  [Parameter(Mandatory)][string]$Link,
  [Parameter(Mandatory)][string]$Target,
  [Parameter(Mandatory)][string]$WorkingDirectory,
  [Parameter(Mandatory)][string]$Arguments,
  [Parameter(Mandatory)][string]$Description
)
$ErrorActionPreference = 'Stop'
# WScript.Shell converts paths through the system ANSI code page. Use the
# Unicode shell link interface and publish only a verified, complete link.
$destination = [IO.Path]::GetFullPath($Link)
$desktop = [IO.Path]::GetDirectoryName($destination)
$name = [guid]::NewGuid().ToString('N') + '.lnk'
$temp = Join-Path $desktop $name
[IO.File]::Open($temp, [IO.FileMode]::CreateNew).Dispose()
try {
  $folder = (New-Object -ComObject Shell.Application).NameSpace($desktop)
  $shortcut = $folder.ParseName($name).GetLink
  $shortcut.Path = $Target
  $shortcut.WorkingDirectory = $WorkingDirectory
  $shortcut.Arguments = $Arguments
  $shortcut.Description = $Description
  $shortcut.Save()
  $saved = $folder.ParseName($name).GetLink
  if ($saved.Path -ne $Target -or $saved.WorkingDirectory -ne $WorkingDirectory -or
      $saved.Arguments -cne $Arguments) {
    throw 'Windows did not preserve the shortcut paths or arguments'
  }
  [IO.File]::Move($temp, $destination)
} finally {
  if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
}
