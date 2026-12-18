# Sends the same Generic Event lines the AI server sends, so the Milestone
# side (Event Server data source, Generic Events, rules/alarms) can be tested
# without the train or the simulator.
#
# Usage:
#   .\bridge\milestone_send_test.ps1 -MilestoneHost 10.0.0.5
#   .\bridge\milestone_send_test.ps1 -MilestoneHost 10.0.0.5 -Port 1234
param(
    [Parameter(Mandatory = $true)][string]$MilestoneHost,
    [int]$Port = 1234,
    [int]$PauseSeconds = 3
)

# Same format as mqtt-service's default MILESTONE_EVENT_TEMPLATE:
#   {category};{train_id};{zone};{source_id};{state}
$events = @(
    "ALARM_HANDLE;NVR;Ve1;Ve1Sai1;ON",
    "ALARM_HANDLE;NVR;Ve1;Ve1Sai1;OFF",
    "CALL_BUTTON;NVR;Viu;ViuSai1;ON",
    "CALL_BUTTON;NVR;Viu;ViuSai1;OFF"
)

foreach ($line in $events) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $client.Connect($MilestoneHost, $Port)
        $writer = New-Object System.IO.StreamWriter($client.GetStream())
        $writer.Write($line + "`r`n")   # CR+LF terminator, as configured on the data source
        $writer.Flush()
        $client.Close()
        Write-Host "sent: $line"
    } catch {
        Write-Host "FAILED: $line -> $($_.Exception.Message)"
        exit 1
    }
    Start-Sleep -Seconds $PauseSeconds
}
Write-Host "Done. Check in Milestone that the 4 events arrived."
