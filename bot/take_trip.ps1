param(
    [ValidatePattern('^STY-\d+-[A-Za-z0-9]+$')][string]$TripId,
    [string]$Candidates,
    [switch]$Resume
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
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
if ($Candidates) {
    if ($TripId -or $Resume) { exit 2 }
    if (@($page[0].FindAll($scope, $any) | Where-Object {
        $_.Current.ClassName -match '\bmodal-title\b' -and -not $_.Current.IsOffscreen
    }).Count) { exit 2 }
    $byId = @{}
    $page[0].FindAll($scope, $any) | Where-Object {
        $_.Current.ControlType.ProgrammaticName -eq 'ControlType.DataItem' -and
        $_.Current.Name -cmatch '^STY-\d+-[A-Za-z0-9]+$'
    } | ForEach-Object {
        $id = $_.Current.Name
        if ($byId.ContainsKey($id)) { $byId[$id] = $null }
        else { $byId[$id] = $_ }
    }
    $chosen = $Candidates.Split(',') | Where-Object {
        $_ -cmatch '^STY-\d+-[A-Za-z0-9]+$' -and $byId[$_]
    } | Select-Object -First 1
    if (-not $chosen) {
        $reload = @($elements | Where-Object {
            $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Button' -and
            $_.Current.IsEnabled -and -not $_.Current.IsOffscreen -and (
                $_.Current.AutomationId -eq 'reload-button' -or
                $_.Current.Name -cin @('Reload Current Page', 'Обновить текущую страницу')
            )
        })
        if ($reload.Count -eq 1) {
            $reload[0].GetCurrentPattern($invoke).Invoke()
            [Console]::WriteLine('reloaded')
        }
        exit 2
    }
    $TripId = $chosen
}
if (-not $TripId) { exit 2 }
if (-not $Resume) {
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
}

function Get-VerifiedAgree {
    $titles = @($window.FindAll($scope, $any) | Where-Object {
        $_.Current.ClassName -match '\bmodal-title\b' -and
        $_.Current.Name -cin @('Take Trip', 'Take Trip(s) from the Marketplace')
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
if ($Candidates) { [Console]::WriteLine("ready $TripId") }
else { [Console]::WriteLine('ready') }
if ([Console]::ReadLine() -cne 'agree') { exit 2 }
$agree = @(Get-VerifiedAgree)
if ($agree.Count -ne 1) { exit 2 }
$agree[0].GetCurrentPattern($invoke).Invoke()
