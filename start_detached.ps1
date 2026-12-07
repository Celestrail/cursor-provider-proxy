$py = 'C:\Users\__USER__\AppData\Local\Programs\Python\Python312\python.exe'
$dir = 'C:\Users\__USER__\.codex\local-proxies\cursor-provider-proxy'
$conn = Get-NetTCPConnection -LocalPort 18083 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($conn) {
    Stop-Process -Id $conn.OwningProcess -Force
    Start-Sleep -Seconds 1
}
$cmd = ('"{0}" "{1}\proxy.py"' -f $py, $dir)
$proc = [System.Diagnostics.ProcessStartInfo]::new()
$proc.FileName = $py
$proc.Arguments = (Join-Path $dir 'proxy.py')
$proc.WorkingDirectory = $dir
$proc.UseShellExecute = $true
$proc.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
[System.Diagnostics.Process]::Start($proc) | Out-Null
Start-Sleep -Seconds 2
try {
    (Invoke-RestMethod 'http://127.0.0.1:18083/health' -TimeoutSec 5) | ConvertTo-Json -Compress
} catch {
    $_.Exception.Message
}

