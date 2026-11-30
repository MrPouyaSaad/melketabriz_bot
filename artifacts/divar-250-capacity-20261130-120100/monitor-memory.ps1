$ErrorActionPreference = 'Stop'
$outputPath = Join-Path $PSScriptRoot 'process-memory.jsonl'
$roots = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -like '*divar-250-capacity-20261130-120100/run_once.py*' } | ForEach-Object { [int]$_.ProcessId })
while ($roots.Count -gt 0) {
    $snapshot = @(Get-CimInstance Win32_Process)
    $owned = [System.Collections.Generic.HashSet[int]]::new()
    foreach ($idValue in $roots) { [void]$owned.Add($idValue) }
    do {
        $added = $false
        foreach ($entry in $snapshot) {
            if ($owned.Contains([int]$entry.ParentProcessId) -and $owned.Add([int]$entry.ProcessId)) { $added = $true }
        }
    } while ($added)
    $live = @($snapshot | Where-Object { $owned.Contains([int]$_.ProcessId) })
    if ($live.Count -eq 0) { break }
    $ram = ($live | Measure-Object -Property WorkingSetSize -Sum).Sum
    @{ utc = [DateTime]::UtcNow.ToString('o'); working_set_sum_mib = [math]::Round($ram / 1MB, 2); process_count = $live.Count } | ConvertTo-Json -Compress | Add-Content -LiteralPath $outputPath -Encoding UTF8
    Start-Sleep -Seconds 2
}
