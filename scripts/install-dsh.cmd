@echo off
chcp 65001 >nul
set "ASM_INSTALL_SCRIPT=%~f0"
powershell.exe -NoProfile -Command "$p=$env:ASM_INSTALL_SCRIPT; $marker='#--POWERSHELL--'; $text=[IO.File]::ReadAllText($p,[Text.Encoding]::UTF8); $i=$text.LastIndexOf($marker,[StringComparison]::Ordinal); if($i -lt 0){exit 2}; $script=[ScriptBlock]::Create($text.Substring($i+$marker.Length)); & $script $p"
set "asmExit=%errorlevel%"
if not "%ASM_INSTALL_YES%"=="1" pause
exit /b %asmExit%
#--POWERSHELL--
param($installerPath)
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding

function Find-InstallLocation {
    $keys = @(
        'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
    )
    Get-ItemProperty -Path $keys -ErrorAction SilentlyContinue |
        Where-Object { $_.DisplayName -eq 'DeepSeek Harness' -and $_.InstallLocation } |
        Select-Object -First 1 -ExpandProperty InstallLocation
}

try {
    $dsh = $env:ASM_INSTALL_DSH
    if (-not $dsh) {
        $location = Find-InstallLocation
        while (-not $location) {
            Write-Host '找不到 DeepSeek Harness 安装位置。请把 DeepSeek Harness.exe 拖进窗口后按回车。'
            $exe = (Read-Host).Trim().Trim('"')
            if ((Test-Path -LiteralPath $exe -PathType Leaf) -and
                ([IO.Path]::GetFileName($exe) -ieq 'DeepSeek Harness.exe')) {
                $location = Split-Path -Parent $exe
            }
        }
        $dsh = Join-Path $location 'resources\runtime\cli\bin\dsh.cmd'
    }
    if (-not (Test-Path -LiteralPath $dsh -PathType Leaf)) {
        throw "找不到 DSH 命令：$dsh"
    }

    $root = Split-Path -Parent $installerPath
    $archives = Get-ChildItem -LiteralPath $root -Filter 'dsh-agent-session-memory-*.tgz' -File |
        ForEach-Object {
            $match = [regex]::Match($_.Name, '^dsh-agent-session-memory-(\d+\.\d+\.\d+)\.tgz$')
            if ($match.Success) {
                [pscustomobject]@{ File = $_; Version = [version]$match.Groups[1].Value }
            }
        } | Sort-Object -Property @{ Expression = { $_.Version }; Descending = $true }
    $archive = $archives | Select-Object -First 1
    if (-not $archive) {
        throw '安装器旁边没有 dsh-agent-session-memory-版本号.tgz。'
    }

    if ($env:ASM_INSTALL_YES -ne '1') {
        while (Get-Process -ErrorAction SilentlyContinue |
            Where-Object { $_.ProcessName -in @('DeepSeek Harness', 'DeepSeekHarness') }) {
            Write-Host '请从系统托盘完全退出 DeepSeek Harness，然后按回车继续。'
            [void](Read-Host)
        }
    }

    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $dsh plugin --profile desktop add --offline $archive.File.FullName 2>&1
        $result = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    $output | ForEach-Object { Write-Host ([string]$_) }
    if ($result -ne 0) {
        exit $result
    }
    Write-Host "已安装 $($archive.Version)。打开 DeepSeek Harness，点左侧「会话汇总」就能用。"
    exit 0
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
