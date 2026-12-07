# cursor-provider-proxy (hotpot) starter for new PC
# Bridges OpenCode Go + Antigravity (agy.exe) + Codex CLI, exposed via ngrok tunnel.
$ErrorActionPreference = 'Continue'
$py    = 'C:\Users\__USER__\AppData\Local\Programs\Python\Python312\python.exe'
$dir   = 'C:\Users\__USER__\.codex\local-proxies\cursor-provider-proxy'
$ngrok = 'C:\Users\__USER__\AppData\Local\ngrok\ngrok.exe'
$agy   = 'C:\Users\__USER__\AppData\Local\agy\bin\agy.exe'

$codexBin = 'C:\Users\__USER__\AppData\Local\OpenAI\Codex\bin\d23520d1e41bfb24\codex.exe'
$env:AGY_BIN = $agy
$env:CODEX_MCP_BIN = $codexBin
$env:CODEX_MCP_CWD = 'J:\Users\__USER__\Documents\novel writing'

# Stop any existing listener on 18083
$conn = Get-NetTCPConnection -LocalPort 18083 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($conn) {
    Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 1
}

$stdoutLog = Join-Path $dir 'proxy.log'
$stderrLog = Join-Path $dir 'proxy.err.log'
Start-Process -FilePath $py -ArgumentList (Join-Path $dir 'proxy.py') -WorkingDirectory $dir -WindowStyle Hidden -RedirectStandardOutput $stdoutLog -RedirectStandardError $stderrLog
Start-Sleep -Seconds 3

# Start ngrok tunnel (reuses fixed free URL if still assigned to this authtoken)
$ngrokProc = Get-Process -Name ngrok -ErrorAction SilentlyContinue
if (-not $ngrokProc) {
    if (Test-Path $ngrok) {
        $ngrokArgs = 'http 127.0.0.1:18083 --url https://__NGROK_TUNNEL__ --log ' + (Join-Path $dir 'ngrok.log') + ' --log-format logfmt'
        Start-Process -FilePath $ngrok -ArgumentList $ngrokArgs -WorkingDirectory $dir -WindowStyle Hidden
        Start-Sleep -Seconds 3
    }
}

try {
    $health = Invoke-RestMethod 'http://127.0.0.1:18083/health' -TimeoutSec 5
    $tunnel = (Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 3).tunnels[0].public_url
    [PSCustomObject]@{ Status = $health.status; Providers = $health.providers; LocalPort = 18083; PublicTunnel = $tunnel; BaseUrl = "$tunnel/v1" } | ConvertTo-Json -Compress
} catch {
    $_.Exception.Message
}




