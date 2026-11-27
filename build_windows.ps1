<#
.SYNOPSIS
    Builds Windows release artifacts under this repository's dist directory.
#>

[CmdletBinding()]
param(
    [switch]$SkipVenvCreation,
    [switch]$RequireInstaller
)

$ErrorActionPreference = "Stop"

function Invoke-BuildCommand([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program exited with code $LASTEXITCODE."
    }
}

$python = (Get-Command python -CommandType Application).Source
if (-not $SkipVenvCreation) {
    $venv = Join-Path $PSScriptRoot ".build_venv"
    $venvPython = Join-Path $venv "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        Invoke-BuildCommand $python @("-m", "venv", $venv)
    }
    $python = $venvPython
}

$iscc = Get-Command ISCC.exe -CommandType Application -ErrorAction SilentlyContinue
$isccPath = $iscc.Source
if (-not $isccPath) {
    foreach ($root in @("$env:LOCALAPPDATA\Programs", "${env:ProgramFiles(x86)}", "$env:ProgramFiles")) {
        if ($root) {
            $candidate = Join-Path $root "Inno Setup 6\ISCC.exe"
            if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                $isccPath = $candidate
                break
            }
        }
    }
}
if (-not $isccPath) {
    if ($RequireInstaller) {
        throw "Inno Setup 6 compiler (ISCC.exe) not found."
    }
    Write-Warning "Inno Setup 6 compiler (ISCC.exe) not found; building the standalone executable only."
}

$requirements = Join-Path $PSScriptRoot "requirements.txt"
Invoke-BuildCommand $python @("-m", "pip", "install", "-r", $requirements, "pyinstaller==6.22.3")

$stage = Join-Path ([IO.Path]::GetTempPath()) ("tgupsend-build-" + [guid]::NewGuid())
New-Item -Path $stage -ItemType Directory | Out-Null
try {
    $stageDist = Join-Path $stage "dist"
    $stageWork = Join-Path $stage "work"
    $spec = Join-Path $PSScriptRoot "tgupsend.spec"
    Invoke-BuildCommand $python @("-m", "PyInstaller", "--clean", "--noconfirm", "--distpath", $stageDist, "--workpath", $stageWork, $spec)

    $exe = Get-Item -LiteralPath (Join-Path $stageDist "tgupsend.exe")
    $version = $exe.VersionInfo.ProductVersion
    if ($exe.Length -le 0 -or $version -notmatch '^\d+\.\d+\.\d+$') {
        throw "PyInstaller output is empty or lacks a release version resource."
    }
    $artifacts = @($exe)

    if ($isccPath) {
        $installerScript = Join-Path $PSScriptRoot "installer\tgupsend.iss"
        Invoke-BuildCommand $isccPath @("/DBinaryDir=$stageDist", "/O$stageDist", $installerScript)
        $setup = Get-Item -LiteralPath (Join-Path $stageDist "tgupsend-setup-v$version.exe")
        if ($setup.Length -le 0) {
            throw "Inno Setup output is empty."
        }
        $artifacts += $setup
    }

    $outputDir = Join-Path $PSScriptRoot "dist"
    $dist = Get-Item -LiteralPath $outputDir -Force -ErrorAction SilentlyContinue
    if ($dist -and (-not $dist.PSIsContainer -or ($dist.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
        throw "Build output must be a regular directory: $outputDir"
    }
    if (-not $dist) {
        New-Item -Path $outputDir -ItemType Directory | Out-Null
    }
    foreach ($artifact in $artifacts) {
        $target = Join-Path $outputDir $artifact.Name
        $existing = Get-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
        if ($existing -and ($existing.PSIsContainer -or ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
            throw "Build artifact target is not a regular file: $target"
        }
        Copy-Item -LiteralPath $artifact.FullName -Destination $target
    }
    foreach ($artifact in $artifacts) {
        Write-Host "Built $(Join-Path $outputDir $artifact.Name)"
    }
} finally {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
