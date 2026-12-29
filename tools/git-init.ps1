$ScriptVersion = "1.0.0"
$DefaultTag = "v1.0.0"
$CommitMessage = "chore(git): initialize repository"
$TagMessage = "Initialisation du repository Git"
# Keep this pattern aligned with repository-audit SemVer smoke tests.
$SemVerTagPattern = "^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-((0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)(\.(0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*))*))?(\+([0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*))?$"

Set-StrictMode -Version 3.0
$ErrorActionPreference = "Stop"

$showHelp = $false
$showVersion = $false
$verboseMode = $false
$dryRun = $false
$path = ""
$remote = ""
$tag = $DefaultTag

function Write-Usage {
    Write-Output "git-init.ps1 $ScriptVersion"
    Write-Output ""
    Write-Output "Usage:"
    Write-Output "  powershell -NoProfile -File tools\git-init.ps1 -p <path> [-t <tag>] [-r <remote>] [-v]"
    Write-Output ""
    Write-Output "Options:"
    Write-Output "  -h, --help       Show version and help."
    Write-Output "      --version    Show version only."
    Write-Output "      --dry-run    Validate and show actions without changing the target."
    Write-Output "  -v, --verbose    Show additional execution traces."
    Write-Output "  -p, --path       Target repository root. Required."
    Write-Output "  -r, --remote     Optional origin remote URL."
    Write-Output "  -t, --tag        SemVer Git tag. Default: $DefaultTag."
}

function Read-OptionValue {
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][int]$Index,
        [Parameter(Mandatory = $true)][string]$OptionName
    )

    if ($Index + 1 -ge $Arguments.Count -or $Arguments[$Index + 1].StartsWith("-")) {
        throw "$OptionName requires a value."
    }

    return $Arguments[$Index + 1]
}

function Get-FullPath {
    param([Parameter(Mandatory = $true)][string]$InputPath)

    if ([System.IO.Path]::IsPathRooted($InputPath)) {
        $fullPath = [System.IO.Path]::GetFullPath($InputPath)
    }
    else {
        $fullPath = [System.IO.Path]::GetFullPath((Join-Path (Get-Location).Path $InputPath))
    }

    $rootPath = [System.IO.Path]::GetPathRoot($fullPath)
    if ($fullPath.Length -eq $rootPath.Length) {
        return $fullPath
    }

    $trimCharacters = @(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
    return $fullPath.TrimEnd($trimCharacters)
}

function Write-Trace {
    param([Parameter(Mandatory = $true)][string]$Message)

    if ($verboseMode) {
        [Console]::Out.WriteLine($Message)
    }
}

function Invoke-Git {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    Write-Trace "git $($Arguments -join ' ')"

    $previousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & git @Arguments 2>&1
        if ($LASTEXITCODE -ne 0) {
            $message = ($output | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine
            throw "git $($Arguments -join ' ') failed: $message"
        }
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }

    return @($output | ForEach-Object { $_.ToString() })
}

function Assert-CommitValidationPrerequisite {
    param([Parameter(Mandatory = $true)][string]$RepositoryPath)

    $commitHook = Join-Path $RepositoryPath ".githooks\commit-msg"
    $commitlintConfig = Join-Path $RepositoryPath "commitlint.config.cjs"
    foreach ($requiredFile in @($commitHook, $commitlintConfig)) {
        if (-not (Test-Path -LiteralPath $requiredFile -PathType Leaf)) {
            throw "Required commit validation file is unavailable: $requiredFile"
        }

        try {
            $stream = [System.IO.File]::OpenRead($requiredFile)
            $stream.Dispose()
        }
        catch {
            throw "Required commit validation file is unreadable: $requiredFile"
        }
    }
}

function Invoke-Commitlint {
    param(
        [Parameter(Mandatory = $true)][string]$CommandPath,
        [Parameter(Mandatory = $true)][string]$MessagePath,
        [Parameter(Mandatory = $true)][string]$ConfigPath
    )

    Write-Trace "commitlint --edit $MessagePath --config $ConfigPath"

    $previousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $CommandPath --edit $MessagePath --config $ConfigPath 2>&1
        if ($LASTEXITCODE -ne 0) {
            $message = ($output | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine
            throw "Commitlint rejected the initial commit message: $message"
        }
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }

    return @($output | ForEach-Object { $_.ToString() })
}

function Resolve-CommitlintCommand {
    $localBin = Join-Path $targetPath "tools\quality\node_modules\.bin"
    foreach ($commandName in @("commitlint.cmd", "commitlint.ps1", "commitlint")) {
        $localCommand = Join-Path $localBin $commandName
        if (Test-Path -LiteralPath $localCommand -PathType Leaf) {
            return $localCommand
        }
    }

    foreach ($commandName in @("commitlint.cmd", "commitlint")) {
        $command = Get-Command $commandName -ErrorAction SilentlyContinue
        if ($null -ne $command) {
            return $command.Source
        }
    }

    throw "commitlint is required to validate the initial commit message."
}

function Invoke-Initializer {
    param([Parameter(Mandatory = $true)][string]$Operation)

    $helper = Join-Path $PSScriptRoot "initialize-repository.py"
    $helperArguments = @("-B", $helper, $Operation, "--path", $targetPath, "--tag", $tag)
    if ($verboseMode) {
        $helperArguments += "--verbose"
    }
    & $pythonCommand @helperArguments
    if ($LASTEXITCODE -ne 0) {
        throw "System initialization $Operation failed."
    }
}

function Resolve-PythonCommand {
    foreach ($commandName in @("python", "python3")) {
        $command = Get-Command $commandName -ErrorAction SilentlyContinue
        if ($null -ne $command) {
            return $command.Source
        }
    }
    throw "Python is required to initialize a composed release ZIP."
}

function Test-GitSuccess {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    $previousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & git @Arguments *> $null
        return $LASTEXITCODE -eq 0
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
}

function Assert-ReadableGitMetadataPath {
    param(
        [Parameter(Mandatory = $true)][string]$RepositoryPath,
        [Parameter(Mandatory = $true)][string]$GitMetadataPath
    )

    try {
        $gitRoot = ((Invoke-Git -Arguments @(
                    "-C", $RepositoryPath, "rev-parse", "--show-toplevel"
                )) -join "").Trim()
    }
    catch {
        throw "Target contains .git metadata, but Git cannot read it as a repository. Repair or remove: $GitMetadataPath"
    }

    $trimCharacters = @(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
    $expectedPath = [System.IO.Path]::GetFullPath($RepositoryPath).TrimEnd($trimCharacters)
    $actualPath = [System.IO.Path]::GetFullPath($gitRoot).TrimEnd($trimCharacters)

    if (-not [string]::Equals($actualPath, $expectedPath, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Target contains .git metadata, but Git cannot read it as a repository. Repair or remove: $GitMetadataPath"
    }
}

function Get-CommittableFile {
    param([Parameter(Mandatory = $true)][string]$RepositoryPath)

    $previewGitDirectory = ""
    try {
        $gitMetadataPath = Join-Path $RepositoryPath ".git"
        if (Test-Path -LiteralPath $gitMetadataPath) {
            Assert-ReadableGitMetadataPath -RepositoryPath $RepositoryPath -GitMetadataPath $gitMetadataPath

            $statusArguments = @(
                "-C", $RepositoryPath, "status", "--porcelain=v1", "-z",
                "--untracked-files=all"
            )
        }
        else {
            $previewGitDirectory = Join-Path `
                ([System.IO.Path]::GetTempPath()) `
                "git-init-preview-$([guid]::NewGuid().ToString('N'))"
            Invoke-Git -Arguments @("init", "--bare", "--initial-branch=main", $previewGitDirectory) | Out-Null
            $statusArguments = @(
                "--git-dir=$previewGitDirectory",
                "--work-tree=$RepositoryPath",
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all"
            )
        }

        $statusText = (Invoke-Git -Arguments $statusArguments) -join ""
        $files = @()
        foreach ($entry in ($statusText -split "`0")) {
            if ($entry.Length -lt 4) {
                continue
            }

            $files += $entry.Substring(3)
        }

        return $files
    }
    finally {
        if (-not [string]::IsNullOrWhiteSpace($previewGitDirectory) -and
            (Test-Path -LiteralPath $previewGitDirectory)) {
            Remove-Item -LiteralPath $previewGitDirectory -Recurse -Force
        }
    }
}

function Test-RiskyPath {
    param([Parameter(Mandatory = $true)][string]$Path)

    $normalizedPath = ($Path -replace "\\", "/").ToLowerInvariant()
    if ($normalizedPath -match "(^|/)(node_modules|vendor|\.venv|venv|env|dist|build|coverage|logs?|var|tmp|temp|\.tmp|\.aws|\.kube|\.ssh)(/|$)") {
        return $true
    }

    foreach ($pattern in @(
            ".env", ".env.*", ".envrc", "*/.envrc", "*.env", "*.env.*",
            "*.secret", "*.secrets",
            ".npmrc", "*/.npmrc", ".pypirc", "*/.pypirc", ".netrc", "*/.netrc",
            "id_rsa", "*/id_rsa", "id_rsa.*", "*/id_rsa.*",
            "id_ed25519", "*/id_ed25519", "id_ed25519.*", "*/id_ed25519.*",
            "*.key", "*.pem", "*.p12", "*.pfx", "*.jks", "*.keystore",
            "*.log", "*.err", "*.out", "*.7z", "*.gz", "*.rar", "*.tar",
            "*.tar.gz", "*.tgz", "*.zip"
        )) {
        if ($normalizedPath -like $pattern) {
            return $true
        }
    }

    return $false
}

$script:ConfirmationInputLines = @()
$script:ConfirmationInputIndex = 0
$script:ConfirmationInputLoaded = $false

function Read-ConfirmationInput {
    if ([Console]::IsInputRedirected) {
        if (-not $script:ConfirmationInputLoaded) {
            while ($true) {
                $line = [Console]::In.ReadLine()
                if ($null -eq $line) {
                    break
                }

                $script:ConfirmationInputLines += $line
            }

            $script:ConfirmationInputLoaded = $true
        }

        if ($script:ConfirmationInputIndex -lt $script:ConfirmationInputLines.Count) {
            $line = $script:ConfirmationInputLines[$script:ConfirmationInputIndex]
            $script:ConfirmationInputIndex++
            return $line
        }

        return ""
    }

    return Read-Host
}

function Read-Confirmation {
    param([Parameter(Mandatory = $true)][string]$Prompt)

    [Console]::Out.WriteLine($Prompt)
    $response = Read-ConfirmationInput
    return ($response -ceq "y" -or $response -ceq "Y")
}

if ($args.Count -eq 0) {
    Write-Usage
    exit 0
}

for ($index = 0; $index -lt $args.Count; $index++) {
    switch ($args[$index]) {
        "-h" { $showHelp = $true }
        "--help" { $showHelp = $true }
        "--version" { $showVersion = $true }
        "--dry-run" { $dryRun = $true }
        "-v" { $verboseMode = $true }
        "--verbose" { $verboseMode = $true }
        "-p" {
            $path = Read-OptionValue -Arguments $args -Index $index -OptionName $args[$index]
            $index++
        }
        "--path" {
            $path = Read-OptionValue -Arguments $args -Index $index -OptionName $args[$index]
            $index++
        }
        "-r" {
            $remote = Read-OptionValue -Arguments $args -Index $index -OptionName $args[$index]
            $index++
        }
        "--remote" {
            $remote = Read-OptionValue -Arguments $args -Index $index -OptionName $args[$index]
            $index++
        }
        "-t" {
            $tag = Read-OptionValue -Arguments $args -Index $index -OptionName $args[$index]
            $index++
        }
        "--tag" {
            $tag = Read-OptionValue -Arguments $args -Index $index -OptionName $args[$index]
            $index++
        }
        default {
            if ($args[$index] -match '^(--remote=|-r.)') {
                throw "--remote requires a separate value."
            }
            throw "Unknown argument: $($args[$index])"
        }
    }
}

if ($showVersion) {
    Write-Output $ScriptVersion
    exit 0
}

if ($showHelp) {
    Write-Usage
    exit 0
}

if ([string]::IsNullOrWhiteSpace($path)) {
    throw "--path is required."
}

if ([string]::IsNullOrWhiteSpace($tag) -or $tag -cnotmatch $SemVerTagPattern) {
    throw "--tag must be a SemVer tag prefixed with v, for example v1.0.0."
}

$sshUserPattern = '^(ssh|git\+ssh|ssh\+git)://[a-z0-9._-]+@[^/@]+(/|$)'
if ($remote -match '://.*[?#]' -or ($remote -match '://[^/]*@' -and $remote -notmatch $sshUserPattern)) {
    throw "--remote must not contain credentials, a query or a fragment."
}

$targetPath = Get-FullPath -InputPath $path
$gitMetadataPath = Join-Path $targetPath ".git"

if (-not (Test-Path -LiteralPath $targetPath -PathType Container)) {
    throw "Target path must be an existing directory: $targetPath"
}

$targetEntries = @(
    Get-ChildItem -LiteralPath $targetPath -Force |
        Where-Object { $_.Name -ne ".git" }
)
if ($targetEntries.Count -eq 0) {
    throw "Target directory must contain files before Git initialization: $targetPath"
}

if (Test-Path -LiteralPath $gitMetadataPath) {
    Assert-ReadableGitMetadataPath -RepositoryPath $targetPath -GitMetadataPath $gitMetadataPath

    $reachableCommits = @(Invoke-Git -Arguments @("-C", $targetPath, "rev-list", "--all", "--max-count=1"))
    if ($reachableCommits.Count -gt 0) {
        throw "Target repository already has commits: $targetPath"
    }

    if (Test-GitSuccess -Arguments @("-C", $targetPath, "rev-parse", "--verify", "refs/tags/$tag")) {
        throw "Tag already exists in target repository: $tag"
    }
}

$remoteDisplay = if ([string]::IsNullOrWhiteSpace($remote)) { "(none)" } else { $remote }

if ($dryRun) {
    $pythonCommand = Resolve-PythonCommand
    Invoke-Initializer -Operation "validate"
    Assert-CommitValidationPrerequisite -RepositoryPath $targetPath
    Resolve-CommitlintCommand | Out-Null
    Write-Output "Dry run: initialize main; prepare system CHANGELOG and staged release artifacts; validate; create the first commit and annotated $tag tag."
    if (-not [string]::IsNullOrWhiteSpace($remote)) {
        Write-Output "Dry run: add origin and push main and tags to $remote."
    }
    exit 0
}

Write-Output "Initialize Git using this information? [y/N]"
Write-Output "Path: $targetPath"
Write-Output "Tag: $tag"
Write-Output "Remote: $remoteDisplay"
$confirmation = Read-ConfirmationInput

if ($confirmation -cne "y" -and $confirmation -cne "Y") {
    Write-Output "Git initialization cancelled."
    exit 0
}

$committableFiles = @(Get-CommittableFile -RepositoryPath $targetPath)
if ($committableFiles.Count -eq 0) {
    throw "No committable files found in target directory: $targetPath"
}

Write-Output "Files Git can commit:"
foreach ($file in $committableFiles) {
    Write-Output "  $file"
}

if (-not (Read-Confirmation -Prompt "Commit these files? [y/N]")) {
    Write-Output "Git commit cancelled."
    exit 0
}

$riskyFiles = @($committableFiles | Where-Object { Test-RiskyPath -Path $_ })
if ($riskyFiles.Count -gt 0) {
    Write-Output "Risky paths detected:"
    foreach ($file in $riskyFiles) {
        Write-Output "  $file"
    }

    if (-not (Read-Confirmation -Prompt "Continue with risky paths? [y/N]")) {
        Write-Output "Git commit cancelled."
        exit 0
    }
}

$pythonCommand = Resolve-PythonCommand
Invoke-Initializer -Operation "validate"
Assert-CommitValidationPrerequisite -RepositoryPath $targetPath
$commitlintCommand = Resolve-CommitlintCommand
$commitlintConfig = Join-Path $targetPath "commitlint.config.cjs"
$commitMessagePath = Join-Path `
    ([System.IO.Path]::GetTempPath()) `
    "git-init-commit-message-$([guid]::NewGuid().ToString('N')).txt"
$utf8WithoutBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText(
    $commitMessagePath,
    "$CommitMessage`n",
    $utf8WithoutBom
)

try {
    Invoke-Git -Arguments @("init", "--initial-branch=main", $targetPath) | Out-Null
    Invoke-Git -Arguments @("-C", $targetPath, "symbolic-ref", "HEAD", "refs/heads/main") | Out-Null
    Invoke-Git -Arguments @(
        "-C", $targetPath, "config", "core.hooksPath", ".githooks"
    ) | Out-Null

    if (Test-GitSuccess -Arguments @("-C", $targetPath, "rev-parse", "--verify", "refs/tags/$tag")) {
        throw "Tag already exists in target repository: $tag"
    }

    Invoke-Initializer -Operation "prepare"
    Invoke-Commitlint `
        -CommandPath $commitlintCommand `
        -MessagePath $commitMessagePath `
        -ConfigPath $commitlintConfig | Out-Null
    Invoke-Git -Arguments @(
        "-C", $targetPath,
        "-c", "core.hooksPath=.githooks",
        "commit",
        "--file=$commitMessagePath",
        "--cleanup=verbatim"
    ) | Out-Null

    $actualCommitMessage = ((Invoke-Git -Arguments @(
                "-C", $targetPath, "log", "-1", "--format=%B"
            )) -join [Environment]::NewLine).TrimEnd([char[]]"`r`n")
    if ($actualCommitMessage -cne $CommitMessage) {
        throw "Recorded commit message differs from the validated message file."
    }
}
finally {
    if (Test-Path -LiteralPath $commitMessagePath) {
        Remove-Item -LiteralPath $commitMessagePath -Force
    }
}

Invoke-Git -Arguments @("-C", $targetPath, "tag", "-a", $tag, "-m", $TagMessage) | Out-Null

if (-not [string]::IsNullOrWhiteSpace($remote)) {
    Invoke-Git -Arguments @("-C", $targetPath, "remote", "add", "origin", $remote) | Out-Null
    Invoke-Git -Arguments @("-C", $targetPath, "push", "-u", "origin", "main", "--tags") | Out-Null
}

Write-Output "Git repository initialized: $targetPath"
