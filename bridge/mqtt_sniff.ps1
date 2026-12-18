# Runs bridge\mqtt_sniff.py, installing paho-mqtt first if it is missing.
# Usage (from anywhere):
#   .\bridge\mqtt_sniff.ps1
#   .\bridge\mqtt_sniff.ps1 -Topic "train/#"
#   .\bridge\mqtt_sniff.ps1 -BrokerHost 10.136.115.96 -Port 8883
param(
    [string]$BrokerHost = "10.136.115.96",
    [int]$Port = 8883,
    [string]$Topic = "#",
    [string]$Out = "mqtt_capture.log"
)

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) {
    $fallback = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    if (Test-Path $fallback) { $python = $fallback }
}
if (-not $python) {
    Write-Error "Python not found. Install Python 3 or add it to PATH."
    exit 1
}

& $python -c "import paho.mqtt.client" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing paho-mqtt==1.6.1 ..."
    & $python -m pip install --quiet --disable-pip-version-check paho-mqtt==1.6.1
    if ($LASTEXITCODE -ne 0) { Write-Error "pip install failed"; exit 1 }
}

$script = Join-Path $PSScriptRoot "mqtt_sniff.py"
& $python $script --host $BrokerHost --port $Port --topic $Topic --out $Out
