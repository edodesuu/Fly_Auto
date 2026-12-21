param(
    [Parameter(Mandatory)][ValidatePattern('^STY-\d+-[A-Za-z0-9]+$')][string]$TripId,
    [Parameter(Mandatory)][string]$Vehicle,
    [Parameter(Mandatory)][string]$Driver,
    [switch]$OpenPicker,
    [switch]$Reveal,
    [switch]$Scroll
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName Accessibility
Add-Type -ReferencedAssemblies Accessibility -Path (Join-Path $PSScriptRoot 'asm_grid.cs')
$process = @(Get-Process ASM -ErrorAction SilentlyContinue)
if ($process.Count -ne 1) { exit 2 }
$processId = [uint32]$process[0].Id
$window = [AsmGrid]::MainWindow($processId)
if ($window -eq [IntPtr]::Zero) { exit 2 }
if ($Scroll) {
    if (-not [AsmGrid]::ScrollToTrip($processId, $window, $TripId)) { exit 3 }
    Write-Output 'scroll_requested'
    exit
}
if ($Reveal) {
    if (-not [AsmGrid]::RevealTrip($window, $TripId)) { exit 3 }
    Write-Output 'selection_requested'
    exit
}
if ($OpenPicker) {
    if (-not [AsmGrid]::OpenVehiclePicker($processId, $window, $TripId)) { exit 3 }
    Write-Output 'picker_requested'
    exit
}
if (-not [AsmGrid]::ActivateDriver($processId, $window, $TripId, $Vehicle, $Driver)) { exit 3 }
Write-Output 'assignment_requested'
