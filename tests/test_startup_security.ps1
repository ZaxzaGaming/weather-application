$ErrorActionPreference = "Stop"
. (Join-Path (Split-Path -Parent $PSScriptRoot) "startup_security.ps1")
if (-not (Get-Command Assert-ProtectedDataPath -ErrorAction SilentlyContinue)) {
    throw "Data validation must be available immediately after loading the startup helpers."
}

$script:item = [pscustomobject]@{
    FullName = "protected-install"
    Attributes = [IO.FileAttributes]::Directory
    PSIsContainer = $true
    Parent = $null
}
$script:children = @()
function Get-Item { param($LiteralPath, [switch]$Force, $ErrorAction) return $script:item }
function Get-ChildItem { param($LiteralPath, [switch]$Recurse, [switch]$Force, $ErrorAction) return $script:children }
function Get-Acl { param($LiteralPath, $ErrorAction) return $script:acl }
function New-TestAcl {
    param([string]$Owner = "S-1-5-32-544", [string]$Rights = "ReadAndExecute")
    $script:acl = New-Object Security.AccessControl.DirectorySecurity
    $script:acl.SetOwner((New-Object Security.Principal.SecurityIdentifier($Owner)))
    $rule = New-Object Security.AccessControl.FileSystemAccessRule(
        (New-Object Security.Principal.SecurityIdentifier("S-1-5-11")), $Rights, "Allow"
    )
    $script:acl.AddAccessRule($rule)
}
function Assert-Rejected {
    param([string]$Expected)
    try { Assert-ProtectedStartupPath -Path "test"; throw "Unexpected acceptance" }
    catch { if ($_.Exception.Message -notlike "*$Expected*") { throw } }
}

New-TestAcl
foreach ($sid in @("S-1-5-18", "S-1-5-32-544")) {
    $script:acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
        (New-Object Security.Principal.SecurityIdentifier($sid)), "FullControl", "Allow"
    )))
}
Assert-ProtectedStartupPath -Path "test"
foreach ($rights in @("Write", "Modify", "FullControl", "Delete", "ChangePermissions", "TakeOwnership")) {
    New-TestAcl -Rights $rights
    Assert-Rejected "Unsafe startup permissions"
}
New-TestAcl -Owner "S-1-5-11"
Assert-Rejected "Unsafe startup owner"
New-TestAcl
$script:children = @([pscustomobject]@{
    FullName = "linked-child"; Attributes = [IO.FileAttributes]::ReparsePoint
})
Assert-Rejected "reparse point"
$script:children = @()
$script:item.Parent = [pscustomobject]@{
    FullName = "parent"; Attributes = [IO.FileAttributes]::Directory; Parent = $null
}
New-TestAcl -Rights "DeleteSubdirectoriesAndFiles"
Assert-Rejected "Unsafe startup permissions"
$script:item.Parent = $null
New-TestAcl
Assert-ProtectedStartupPath -Path "test"
Write-Output "Startup ACL regression checks passed."
