$pys = 'C:\Users\__USER__\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$dir = '__PROXY_HOME__'
$env:CURSOR_PROVIDER_PROXY_PORT='18084'
$out = Join-Path $dir 'proxy-18084.out.log'
$err = Join-Path $dir 'proxy-18084.err.log'
$proc = Start-Process -FilePath $pys -ArgumentList $dir+'\'+'proxy.py' -PassThru -WindowStyle Hidden
$proc | Out-File -FilePath $out -Append


