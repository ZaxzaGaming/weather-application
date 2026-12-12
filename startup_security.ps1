    function Assert-ProtectedDataPath {
        param([Parameter(Mandatory = $true)][string]$Path)

        $trustedOwners = @(
            "S-1-5-18",
            "S-1-5-32-544",
            "S-1-5-19",
            "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
        )
        $trustedWriters = @("S-1-5-18", "S-1-5-32-544", "S-1-5-19")
        $fullPath = [IO.Path]::GetFullPath($Path)
        if (-not [IO.Path]::IsPathRooted($Path)) {
            throw "Data directory must be an absolute path."
        }
        $item = Get-Item -LiteralPath $fullPath -Force -ErrorAction Stop
        if (-not $item.PSIsContainer) {
            throw "Data path is not a directory: $fullPath"
        }
        $entries = @($item) + @(Get-ChildItem -LiteralPath $item.FullName -Recurse -Force -ErrorAction Stop)
        $writeRights = [Security.AccessControl.FileSystemRights](
            "Write, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership"
        )
        $serviceCanWriteRoot = $false
        foreach ($entry in $entries) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Data path contains a reparse point: $($entry.FullName)"
            }
            $acl = Get-Acl -LiteralPath $entry.FullName -ErrorAction Stop
            $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
            if ($owner -notin $trustedOwners) {
                throw "Unsafe data owner on '$($entry.FullName)'."
            }
            foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
                if ($rule.AccessControlType -ne "Allow" -or
                    ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly)) {
                    continue
                }
                $canWrite = (($rule.FileSystemRights -band $writeRights) -or
                    ([int64]$rule.FileSystemRights -band 0x50000000))
                if ($entry.FullName -eq $item.FullName -and
                    $rule.IdentityReference.Value -eq "S-1-5-19" -and $canWrite) {
                    $serviceCanWriteRoot = $true
                }
                if ($canWrite -and $rule.IdentityReference.Value -notin $trustedWriters) {
                    throw "Unsafe data permissions on '$($entry.FullName)': '$($rule.IdentityReference)' can modify it."
                }
            }
        }
        if (-not $serviceCanWriteRoot) {
            throw "LocalService must be able to write operational data in '$fullPath'."
        }

        $parent = $item.Parent
        while ($null -ne $parent) {
            if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Data path has a reparse-point ancestor: $($parent.FullName)"
            }
            $acl = Get-Acl -LiteralPath $parent.FullName -ErrorAction Stop
            if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin @(
                    "S-1-5-18", "S-1-5-32-544",
                    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464")) {
                throw "Unsafe data ancestor owner: $($parent.FullName)"
            }
            foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
                if ($rule.AccessControlType -eq "Allow" -and
                    -not ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) -and
                    $rule.IdentityReference.Value -notin @(
                        "S-1-5-18", "S-1-5-32-544",
                        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464") -and
                    (($rule.FileSystemRights -band [Security.AccessControl.FileSystemRights]::DeleteSubdirectoriesAndFiles) -or
                     ([int64]$rule.FileSystemRights -band 0x10000000))) {
                    throw "Unsafe data ancestor permissions: $($parent.FullName)"
                }
            }
            $parent = $parent.Parent
        }
    }

function Assert-ProtectedStartupPath {
    param([Parameter(Mandatory = $true)][string]$Path, [switch]$RootOnly)

    $trusted = @(
        "S-1-5-18",
        "S-1-5-32-544",
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
    )
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    $entries = @($item)
    if ($item.PSIsContainer -and -not $RootOnly) {
        $entries += @(Get-ChildItem -LiteralPath $item.FullName -Recurse -Force -ErrorAction Stop)
    }
    $writeRights = [Security.AccessControl.FileSystemRights](
        "Write, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership"
    )
    foreach ($entry in $entries) {
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Startup path contains a reparse point: $($entry.FullName)"
        }
        $acl = Get-Acl -LiteralPath $entry.FullName -ErrorAction Stop
        $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
        if ($owner -notin $trusted) {
            throw "Unsafe startup owner on '$($entry.FullName)'. Use SYSTEM, Administrators or TrustedInstaller ownership."
        }
        foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
            if ($rule.AccessControlType -eq "Allow" -and
                -not ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) -and
                $rule.IdentityReference.Value -notin $trusted -and
                (($rule.FileSystemRights -band $writeRights) -or
                 ([int64]$rule.FileSystemRights -band 0x50000000))) {
                throw "Unsafe startup permissions on '$($entry.FullName)': '$($rule.IdentityReference)' can modify it."
            }
        }
    }
    $parent = $item.Parent
    if (-not $item.PSIsContainer) { $parent = $item.Directory }
    while ($null -ne $parent) {
        if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Startup path has a reparse-point ancestor: $($parent.FullName)"
        }
        $acl = Get-Acl -LiteralPath $parent.FullName -ErrorAction Stop
        if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) {
            throw "Unsafe startup ancestor owner: $($parent.FullName)"
        }
        foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
            if ($rule.AccessControlType -eq "Allow" -and
                -not ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) -and
                $rule.IdentityReference.Value -notin $trusted -and
                (($rule.FileSystemRights -band [Security.AccessControl.FileSystemRights]::DeleteSubdirectoriesAndFiles) -or
                 ([int64]$rule.FileSystemRights -band 0x10000000))) {
                throw "Unsafe startup ancestor permissions: $($parent.FullName)"
            }
        }
        $parent = $parent.Parent
    }
}
