param(
    [int]$Port = 8501,
    [switch]$Offline
)

$workspace = Split-Path -Parent $PSScriptRoot
$priorPythonPath = $env:PYTHONPATH
$priorOffline = $env:APP_OFFLINE
$priorView = $env:APP_VIEW
$probe = [Net.Sockets.TcpClient]::new()
try {
    $probe.Connect('127.0.0.1', $Port)
    throw "Port $Port is already in use. Stop the existing Demo before starting it again."
} catch [Net.Sockets.SocketException] {
    if ($_.Exception.SocketErrorCode -ne [Net.Sockets.SocketError]::ConnectionRefused) { throw }
} finally {
    $probe.Dispose()
}
try {
    $paths = @(
        $PSScriptRoot,
        (Join-Path $workspace 'review_search/.deps'),
        (Join-Path $PSScriptRoot '.venv-c/Lib/site-packages')
    ) | Where-Object { Test-Path -LiteralPath $_ }
    $env:PYTHONPATH = (@($paths) + @($priorPythonPath) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
    $env:APP_VIEW = 'demo'
    if ($Offline) { $env:APP_OFFLINE = '1' }
    python -m streamlit run (Join-Path $PSScriptRoot 'app.py') --server.address 127.0.0.1 --server.port $Port --server.headless true --server.fileWatcherType none --server.runOnSave false
} finally {
    $env:PYTHONPATH = $priorPythonPath
    $env:APP_OFFLINE = $priorOffline
    $env:APP_VIEW = $priorView
}
