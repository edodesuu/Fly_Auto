param(
    [ValidatePattern('^STY-\d+-[A-Za-z0-9]+$')][string]$TripId,
    [switch]$DriverPicker
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName Accessibility
Add-Type -ReferencedAssemblies Accessibility -Path (Join-Path $PSScriptRoot 'asm_grid.cs')
$process = @(Get-Process ASM -ErrorAction SilentlyContinue)
if ($process.Count -ne 1) { exit 2 }
$window = [AsmGrid]::MainWindow([uint32]$process[0].Id)
if ($window -eq [IntPtr]::Zero) { exit 2 }
if ($DriverPicker) {
    if ($TripId) {
        $matches = @([AsmGrid]::Read($window, $TripId).ToArray())
        if ($matches.Count -ne 1 -or $matches[0].trip_row_selected -ne 'yes' -or
            $matches[0].vehicle_cell_visible -ne 'yes') { exit 3 }
    }
    $drivers = [AsmGrid]::ReadDriverPicker([uint32]$process[0].Id)
    ConvertTo-Json -InputObject @($drivers.ToArray()) -Compress
    exit
}
$rows = [AsmGrid]::Read($window, $TripId)
ConvertTo-Json -InputObject @($rows.ToArray()) -Compress
