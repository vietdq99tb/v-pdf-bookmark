[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$TargetDir = (Join-Path -Path $HOME -ChildPath '.gemini\config\skills\v-pdf-bookmark'),

    [Parameter(Mandatory = $false)]
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

# Resolve source skill root strictly via literal paths (survives [Skill] brackets & Vietnamese Unicode)
$ScriptDir = $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($ScriptDir)) {
    $ScriptDir = [System.IO.Path]::GetDirectoryName($MyInvocation.MyCommand.Path)
}
$SourceRoot = [System.IO.Path]::GetDirectoryName($ScriptDir)

$RequiredSourceFiles = @(
    (Join-Path -Path $SourceRoot -ChildPath 'SKILL.md'),
    (Join-Path -Path $SourceRoot -ChildPath 'scripts\vpdf_bookmark.py'),
    (Join-Path -Path $SourceRoot -ChildPath 'references\outline-schema.json'),
    (Join-Path -Path $SourceRoot -ChildPath 'agents\openai.yaml')
)

foreach ($req in $RequiredSourceFiles) {
    if (-not (Test-Path -LiteralPath $req -PathType Leaf)) {
        $errObj = [ordered]@{
            status  = 'ERROR'
            message = "Missing required source file: $req"
        }
        Write-Output ($errObj | ConvertTo-Json -Compress)
        exit 2
    }
}

# Optional clean reset of target directory
if ($Clean -and (Test-Path -LiteralPath $TargetDir)) {
    Remove-Item -LiteralPath $TargetDir -Recurse -Force
}

# Create target directory tree via .NET API (100% immune to PowerShell wildcard brackets)
[void][System.IO.Directory]::CreateDirectory($TargetDir)
$TargetScriptsDir = Join-Path -Path $TargetDir -ChildPath 'scripts'
$TargetRefsDir = Join-Path -Path $TargetDir -ChildPath 'references'
$TargetAgentsDir = Join-Path -Path $TargetDir -ChildPath 'agents'
[void][System.IO.Directory]::CreateDirectory($TargetScriptsDir)
[void][System.IO.Directory]::CreateDirectory($TargetRefsDir)
[void][System.IO.Directory]::CreateDirectory($TargetAgentsDir)

$FilesCopied = 0

# 1. Copy SKILL.md
$SrcSkillMd = Join-Path -Path $SourceRoot -ChildPath 'SKILL.md'
$DstSkillMd = Join-Path -Path $TargetDir -ChildPath 'SKILL.md'
Copy-Item -LiteralPath $SrcSkillMd -Destination $DstSkillMd -Force
$FilesCopied++

# 2. Copy scripts/ (runtime .py and .ps1 files only; excludes __pycache__, *.pyc, temp files)
$SrcScriptsDir = Join-Path -Path $SourceRoot -ChildPath 'scripts'
$ScriptFiles = Get-ChildItem -LiteralPath $SrcScriptsDir -File | Where-Object {
    ($_.Extension -eq '.py' -or $_.Extension -eq '.ps1') -and ($_.Name -notlike '*.tmp*')
}
foreach ($file in $ScriptFiles) {
    $dst = Join-Path -Path $TargetScriptsDir -ChildPath $file.Name
    Copy-Item -LiteralPath $file.FullName -Destination $dst -Force
    $FilesCopied++
}

# 3. Copy references/ (all runtime schema & pattern reference files)
$SrcRefsDir = Join-Path -Path $SourceRoot -ChildPath 'references'
$RefFiles = Get-ChildItem -LiteralPath $SrcRefsDir -File | Where-Object {
    $_.Extension -eq '.json' -or $_.Extension -eq '.md'
}
foreach ($file in $RefFiles) {
    $dst = Join-Path -Path $TargetRefsDir -ChildPath $file.Name
    Copy-Item -LiteralPath $file.FullName -Destination $dst -Force
    $FilesCopied++
}

# 4. Copy agents/openai.yaml (cross-agent skill metadata manifest)
$SrcOpenAiYaml = Join-Path -Path $SourceRoot -ChildPath 'agents\openai.yaml'
$DstOpenAiYaml = Join-Path -Path $TargetAgentsDir -ChildPath 'openai.yaml'
Copy-Item -LiteralPath $SrcOpenAiYaml -Destination $DstOpenAiYaml -Force
$FilesCopied++

# Post-copy verification
$VerifyTargets = @(
    (Join-Path -Path $TargetDir -ChildPath 'SKILL.md'),
    (Join-Path -Path $TargetDir -ChildPath 'scripts\vpdf_bookmark.py'),
    (Join-Path -Path $TargetDir -ChildPath 'references\outline-schema.json'),
    (Join-Path -Path $TargetDir -ChildPath 'agents\openai.yaml')
)
foreach ($vt in $VerifyTargets) {
    if (-not (Test-Path -LiteralPath $vt -PathType Leaf)) {
        $errObj = [ordered]@{
            status  = 'ERROR'
            message = "Post-copy verification failed for: $vt"
        }
        Write-Output ($errObj | ConvertTo-Json -Compress)
        exit 6
    }
}

$ResolvedTarget = (Resolve-Path -LiteralPath $TargetDir).ProviderPath
$Summary = [ordered]@{
    status       = 'OK'
    target_dir   = $ResolvedTarget
    files_copied = $FilesCopied
}
Write-Output ($Summary | ConvertTo-Json -Compress)
exit 0
