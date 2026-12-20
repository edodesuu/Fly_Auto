param([Parameter(Mandatory)][ValidatePattern('^STY-\d+-[A-Za-z0-9]+$')][string]$TripId)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
$scope = [System.Windows.Automation.TreeScope]::Descendants
$any = [System.Windows.Automation.Condition]::TrueCondition
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$invoke = [System.Windows.Automation.InvokePattern]::Pattern
$windows = @(Get-Process firefox -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0)
if ($windows.Count -ne 1) { exit 2 }
$window = [System.Windows.Automation.AutomationElement]::FromHandle($windows[0].MainWindowHandle)
$elements = $window.FindAll($scope, $any)
$page = @($elements | Where-Object {
    $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Document' -and
    $_.Current.Name -match 'Sentry.*Marketplace'
})
if ($page.Count -ne 1) { exit 2 }
$cells = @($page[0].FindAll($scope, $any) | Where-Object {
    $_.Current.ControlType.ProgrammaticName -eq 'ControlType.DataItem' -and $_.Current.Name -ceq $TripId
})
if ($cells.Count -ne 1) { exit 2 }
$operations = $walker.GetFirstChild($walker.GetParent($cells[0]))
if ($operations.Current.ClassName -notmatch '\boperations\b') { exit 2 }
$take = @($operations.FindAll($scope, $any) | Where-Object {
    $_.Current.ClassName -match '\bjs-btn-activate\b' -and $_.Current.IsEnabled
})
if ($take.Count -ne 1) { exit 2 }
$take[0].GetCurrentPattern($invoke).Invoke()

function Get-VerifiedAgree {
    $titles = @($window.FindAll($scope, $any) | Where-Object {
        $_.Current.ClassName -eq 'modal-title' -and $_.Current.Name -eq 'Take Trip'
    })
    if ($titles.Count -ne 1) { return }
    $dialog = $walker.GetParent($titles[0])
    $children = $dialog.FindAll($scope, $any)
    $ids = @(foreach ($element in $children) {
        [regex]::Matches($element.Current.Name, 'STY-\d+-[A-Za-z0-9]+').Value
    }) | Where-Object { $_ } | Sort-Object -Unique
    if (@($ids).Count -ne 1 -or $ids -cne $TripId) { return }
    $children | Where-Object {
        $_.Current.Name -eq 'Agree' -and $_.Current.ClassName -match '\bjs-agree-btn\b' -and
        $_.Current.IsEnabled
    }
}

for ($attempt = 0; $attempt -lt 8; $attempt++) {
    $agree = @(Get-VerifiedAgree)
    if ($agree.Count -eq 1) { break }
    Start-Sleep -Milliseconds 350
}
if ($agree.Count -ne 1) { exit 2 }
[Console]::WriteLine('ready')
if ([Console]::ReadLine() -cne 'agree') { exit 2 }
$agree = @(Get-VerifiedAgree)
if ($agree.Count -ne 1) { exit 2 }
$agree[0].GetCurrentPattern($invoke).Invoke()
