[CmdletBinding()]
param(
    [string]$Python,
    [switch]$SkipPlaywright,
    [switch]$NoSetup,
    [switch]$ForceRecreateVenv,
    [switch]$Help
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Show-Help {
    @"
Telecom Agent installer (PowerShell)

Usage:
  .\install.ps1 [options]

Options:
  -Python <cmd>          Specify the Python executable (default: auto-detect py / python / python3)
  -SkipPlaywright        Skip Playwright Chromium installation
  -NoSetup               Do not run telecom-agent setup after installation
  -ForceRecreateVenv     Force recreate the .venv virtual environment
  -Help                  Show this help message
"@
}

function Write-Log {
    param([string]$Message)

    Write-Host ""
    Write-Host "[telecom-agent-install] $Message"
}

function Resolve-PythonCommand {
    param([string]$RequestedPython)

    if ($RequestedPython) {
        if (-not (Get-Command $RequestedPython -ErrorAction SilentlyContinue)) {
            throw "Python executable not found: $RequestedPython"
        }
        return [pscustomobject]@{
            Executable = $RequestedPython
            PrefixArgs = @()
        }
    }

    $candidates = @(
        @{ Executable = "py";      PrefixArgs = @("-3") },
        @{ Executable = "python";  PrefixArgs = @() },
        @{ Executable = "python3"; PrefixArgs = @() }
    )

    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.Executable -ErrorAction SilentlyContinue)) {
            continue
        }

        try {
            & $candidate.Executable @($candidate.PrefixArgs + @("--version")) *> $null
            if ($LASTEXITCODE -eq 0) {
                return [pscustomobject]@{
                    Executable = $candidate.Executable
                    PrefixArgs = $candidate.PrefixArgs
                }
            }
        }
        catch {
        }
    }

    throw "No usable Python found. Please install Python 3.10+ or specify one with -Python."
}

function Invoke-PythonCommand {
    param(
        [Parameter(Mandatory = $true)]
        [pscustomobject]$PythonCommand,
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments,
        [Parameter(Mandatory = $true)]
        [string]$ErrorMessage
    )

    & $PythonCommand.Executable @($PythonCommand.PrefixArgs + $Arguments)
    if ($LASTEXITCODE -ne 0) {
        throw $ErrorMessage
    }
}

function Invoke-ExternalCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Executable,
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments,
        [Parameter(Mandatory = $true)]
        [string]$ErrorMessage
    )

    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw $ErrorMessage
    }
}

if ($Help) {
    Show-Help
    exit 0
}

# This script lives in <repo>/install/ ; the project root is its parent.
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir

if (-not (Test-Path (Join-Path $ProjectDir "pyproject.toml"))) {
    throw "pyproject.toml not found in $ProjectDir (expected the repository root). Re-clone the repo and run install\install.ps1."
}

$PythonCommand = Resolve-PythonCommand -RequestedPython $Python

Invoke-PythonCommand -PythonCommand $PythonCommand -Arguments @(
    "-c",
    "import sys; sys.exit('Python 3.10 or higher is required.') if sys.version_info < (3, 10) else None"
) -ErrorMessage "Python version check failed."

$VenvDir = Join-Path $ProjectDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

if (-not $NoSetup) {
    & $PythonCommand.Executable @($PythonCommand.PrefixArgs + @(
        "-c", "import sys; sys.path.insert(0, sys.argv[1]); from telecom_agent.bootstrap import main; raise SystemExit(main(['--prepare-install']))", $ProjectDir
    ))
    if ($LASTEXITCODE -eq 20) { exit 0 }
    if ($LASTEXITCODE -ne 0) { throw "Installation preflight stopped. Existing installations were not replaced." }
}

if ($ForceRecreateVenv -and (Test-Path $VenvDir)) {
    $ResolvedVenv = (Resolve-Path -LiteralPath $VenvDir).Path
    $ExpectedVenv = [System.IO.Path]::GetFullPath((Join-Path $ProjectDir ".venv"))
    if ($ResolvedVenv -ne $ExpectedVenv -or ((Get-Item -LiteralPath $VenvDir).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Refusing to recreate an environment outside the installation directory."
    }
    $Answer = Read-Host "Delete and recreate this virtual environment: $ResolvedVenv ? [y/N]"
    if ($Answer -notin @("y", "Y", "yes")) { exit 0 }
    Remove-Item -LiteralPath $ResolvedVenv -Recurse -Force
}

if ((Test-Path $VenvDir) -and -not (Test-Path $VenvPython)) {
    throw "The virtual environment is incomplete. Inspect $VenvDir and rerun with -ForceRecreateVenv to confirm its replacement."
}

if (-not (Test-Path $VenvDir)) {
    Write-Log "Creating virtual environment: $VenvDir"
    Invoke-PythonCommand -PythonCommand $PythonCommand -Arguments @("-m", "venv", $VenvDir) -ErrorMessage "Failed to create virtual environment."
}

Write-Log "Upgrading pip"
Invoke-ExternalCommand -Executable $VenvPython -Arguments @("-m", "pip", "install", "--upgrade", "pip") -ErrorMessage "Failed to upgrade pip."

Write-Log "Installing Telecom Agent"
Invoke-ExternalCommand -Executable $VenvPython -Arguments @("-m", "pip", "install", "-e", $ProjectDir) -ErrorMessage "Failed to install Telecom Agent."

# Windows 上 editable install 的 .pth 文件偶尔会失效或丢失，
# 手动写一个兜底 .pth 确保 telecom_agent 包始终可被找到
Write-Log "Writing path file for editable install (Windows fallback)"
try {
    $SitePackages = & $VenvPython -c "import site; print(site.getsitepackages()[0])" 2>$null
    if ($SitePackages) {
        $PthFile = Join-Path $SitePackages "telecom_agent_editable_path.pth"
        $ProjectDir | Set-Content -Path $PthFile -Encoding UTF8
        Write-Host "  Wrote $PthFile"
    }
} catch {
    Write-Host "  (Could not write .pth file, this is non-fatal)"
}

if (-not $SkipPlaywright) {
    Write-Log "Installing Playwright Chromium"
    Invoke-ExternalCommand -Executable $VenvPython -Arguments @("-m", "playwright", "install", "chromium") -ErrorMessage "Failed to install Playwright Chromium."
}

if (-not $NoSetup) {
    Write-Log "Launching telecom-agent setup"
    $PathArgs = @()
    $env:TELECOM_AGENT_SETUP_SESSION = [guid]::NewGuid().ToString('N')
    & $VenvPython -m telecom_agent setup
    $SetupExit = $LASTEXITCODE
    if ($SetupExit -eq 0) {
        & $VenvPython -c "from telecom_agent.bootstrap import confirm_default_launch; raise SystemExit(0 if confirm_default_launch() else 20)"
        if ($LASTEXITCODE -eq 0) {
            $VenvScripts = Join-Path $VenvDir "Scripts"
            $CurrentUserPath = [System.Environment]::GetEnvironmentVariable("PATH", "User")
            $OtherEntries = @($CurrentUserPath -split ';' | Where-Object { $_ -and $_ -ne $VenvScripts })
            [System.Environment]::SetEnvironmentVariable("PATH", (@($VenvScripts) + $OtherEntries -join ';'), "User")
            $env:PATH = "$VenvScripts;$env:PATH"
            Write-Log "Default command path: $VenvScripts"
            $PathArgs = @("--path-configured")
        }
    }
    & $VenvPython -m telecom_agent.install_messages --platform windows --python $VenvPython --setup-exit $SetupExit @PathArgs
    exit $SetupExit
}

& $VenvPython -m telecom_agent.install_messages --platform windows --python $VenvPython
exit $LASTEXITCODE
