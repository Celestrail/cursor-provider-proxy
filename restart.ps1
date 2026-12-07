$py = 'C:\Users\__USER__\AppData\Local\Programs\Python\Python312\python.exe'
$dir = 'C:\Users\__USER__\.codex\local-proxies\cursor-provider-proxy'
$ngrok = 'C:\Users\__USER__\AppData\Local\ngrok\ngrok.exe'

$conn = Get-NetTCPConnection -LocalPort 18083 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($conn) {
    Stop-Process -Id $conn.OwningProcess -Force
    Start-Sleep -Seconds 1
}

$stdoutLog = Join-Path $dir 'proxy.log'
$stderrLog = Join-Path $dir 'proxy.err.log'
Start-Process -FilePath $py -ArgumentList (Join-Path $dir 'proxy.py') -WorkingDirectory $dir -WindowStyle Hidden -RedirectStandardOutput $stdoutLog -RedirectStandardError $stderrLog
Start-Sleep -Seconds 2

$ngrokProc = Get-Process -Name ngrok -ErrorAction SilentlyContinue
if (-not $ngrokProc) {
    if (Test-Path $ngrok) {
        $ngrokInfo = [System.Diagnostics.ProcessStartInfo]::new()
        $ngrokInfo.FileName = $ngrok
        $ngrokInfo.Arguments = 'http 127.0.0.1:18083 --url https://__NGROK_TUNNEL__ --log ' + (Join-Path $dir 'ngrok.log') + ' --log-format logfmt'
        $ngrokInfo.WorkingDirectory = $dir
        $ngrokInfo.UseShellExecute = $true
        $ngrokInfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
        [System.Diagnostics.Process]::Start($ngrokInfo) | Out-Null
        Start-Sleep -Seconds 2
    }
}

try {
    $health = Invoke-RestMethod 'http://127.0.0.1:18083/health' -TimeoutSec 5
    $tunnel = (Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 3).tunnels[0].public_url
    [PSCustomObject]@{
        Status = $health.status
        Providers = $health.providers
        LocalPort = 18083
        PublicTunnel = $tunnel
        BaseUrl = "$tunnel/v1"
    } | ConvertTo-Json -Compress
} catch {
    $_.Exception.Message
}


