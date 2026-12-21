using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using Accessibility;

public static class AsmGrid
{
    private const int Table = 24;
    private const int Cell = 29;

    private delegate bool EnumWindow(IntPtr window, IntPtr parameter);

    [DllImport("user32.dll")]
    private static extern bool EnumChildWindows(IntPtr window, EnumWindow callback, IntPtr parameter);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindow callback, IntPtr parameter);

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);

    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr window);

    [DllImport("user32.dll")]
    private static extern IntPtr GetWindow(IntPtr window, uint relation);

    [DllImport("user32.dll")]
    private static extern int GetClassName(IntPtr window, StringBuilder name, int capacity);

    [StructLayout(LayoutKind.Sequential)]
    private struct Point { public int X; public int Y; }

    [DllImport("user32.dll")]
    private static extern IntPtr WindowFromPoint(Point point);

    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr window);

    [DllImport("user32.dll")]
    private static extern bool GetCursorPos(out Point point);

    [DllImport("user32.dll")]
    private static extern bool SetCursorPos(int x, int y);

    [DllImport("user32.dll")]
    private static extern void mouse_event(uint flags, uint dx, uint dy, int data, UIntPtr extraInfo);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

    [DllImport("oleacc.dll")]
    private static extern int AccessibleObjectFromWindow(IntPtr window, uint objectId, ref Guid iid,
        [MarshalAs(UnmanagedType.Interface)] out IAccessible accessible);

    [DllImport("oleacc.dll")]
    private static extern int AccessibleChildren(IAccessible accessible, int start, int count,
        [Out, MarshalAs(UnmanagedType.LPArray, SizeParamIndex = 2)] object[] items, out int obtained);

    private static readonly Regex TripId = new Regex(@"^STY-\d+-[A-Za-z0-9]+$");
    private static readonly string[] Columns = {
        "Veh#", "PU Time", "LPU", "DO Time", "AA Est. PU Time", "AA Est. DO Time", "PU Zone", "DO Zone"
    };
    private static readonly string[] DriverColumns = { "Car #", "Driver Name", "Working Time" };

    public static IntPtr MainWindow(uint processId)
    {
        var windows = new List<IntPtr>();
        EnumWindows(delegate(IntPtr window, IntPtr parameter)
        {
            uint owner;
            GetWindowThreadProcessId(window, out owner);
            if (owner != processId || !IsWindowVisible(window) || GetWindow(window, 4) != IntPtr.Zero)
                return true;
            var name = new StringBuilder(128);
            GetClassName(window, name, name.Capacity);
            if (name.ToString().StartsWith("WindowsForms10.Window.", StringComparison.Ordinal))
                windows.Add(window);
            return true;
        }, IntPtr.Zero);
        return windows.Count == 1 ? windows[0] : IntPtr.Zero;
    }

    private sealed class Node
    {
        private readonly IAccessible accessible;
        private readonly object id;

        public Node(IAccessible accessible, object id)
        {
            this.accessible = accessible;
            this.id = id;
        }

        public int Role { get { return Convert.ToInt32(accessible.get_accRole(id)); } }
        private int State { get { return Convert.ToInt32(accessible.get_accState(id)); } }
        public string Name { get { return accessible.get_accName(id) ?? ""; } }
        public string Value { get { return accessible.get_accValue(id) ?? ""; } }
        public string DefaultAction { get { return accessible.get_accDefaultAction(id) ?? ""; } }
        public bool HasAction { get { return !String.IsNullOrEmpty(DefaultAction); } }
        public bool IsSelected { get { return (State & 6) != 0; } }
        public void Activate() { accessible.accDoDefaultAction(id); }
        public void Select() { accessible.accSelect(3, id); }

        public string Location()
        {
            int x, y, width, height;
            accessible.accLocation(out x, out y, out width, out height, id);
            return x + "," + y + "," + width + "," + height;
        }

        public bool IsVisible
        {
            get
            {
                const int unavailable = 1;
                const int invisible = 0x8000;
                const int offscreen = 0x10000;
                if ((State & (unavailable | invisible | offscreen)) != 0) return false;
                int x, y, width, height;
                accessible.accLocation(out x, out y, out width, out height, id);
                return width > 0 && height > 0;
            }
        }

        public IEnumerable<Node> Children()
        {
            if (!(id is int) || (int)id != 0) yield break;
            int total = accessible.accChildCount;
            for (int start = 0; start < total; start += 128)
            {
                int size = Math.Min(128, total - start);
                var items = new object[size];
                int obtained;
                if (AccessibleChildren(accessible, start, size, items, out obtained) < 0)
                    yield break;
                for (int i = 0; i < obtained; i++)
                {
                    var child = items[i] as IAccessible;
                    if (child != null) yield return new Node(child, 0);
                    else if (items[i] is int) yield return new Node(accessible, items[i]);
                }
            }
        }
    }

    public static List<Dictionary<string, string>> Read(IntPtr window, string filter)
    {
        return Read(window, filter, null);
    }

    private static List<Dictionary<string, string>> Read(IntPtr window, string filter, List<Node> vehicleCells)
    {
        var rows = new List<Dictionary<string, string>>();
        EnumChildWindows(window, delegate(IntPtr child, IntPtr parameter)
        {
            IAccessible accessible;
            Guid iid = typeof(IAccessible).GUID;
            if (AccessibleObjectFromWindow(child, 0xfffffffc, ref iid, out accessible) != 0 || accessible == null)
                return true;
            try
            {
                var table = new Node(accessible, 0);
                if (table.Role == Table) ReadTable(table, rows, filter, vehicleCells);
            }
            catch (COMException)
            {
                // A control can close while ASM refreshes. Its incomplete rows are discarded.
            }
            return true;
        }, IntPtr.Zero);
        return rows;
    }

    public static List<Dictionary<string, string>> ReadDriverPicker(uint processId)
    {
        return ScanDriverPicker(processId, null, null, null);
    }

    private static List<Dictionary<string, string>> ScanDriverPicker(
        uint processId, string vehicle, string driver, List<Node> matchingCells)
    {
        var rows = new List<Dictionary<string, string>>();
        EnumWindow inspect = delegate(IntPtr window, IntPtr parameter)
        {
            uint owner;
            GetWindowThreadProcessId(window, out owner);
            if (owner != processId || !IsWindowVisible(window)) return true;
            Guid iid = typeof(IAccessible).GUID;
            IAccessible accessible;
            if (AccessibleObjectFromWindow(window, 0xfffffffc, ref iid, out accessible) != 0 || accessible == null)
                return true;
            try
            {
                FindRosters(new Node(accessible, 0), rows, 0, vehicle, driver, matchingCells);
            }
            catch (COMException)
            {
                // The picker can close when the operator changes focus.
            }
            return true;
        };
        EnumWindows(delegate(IntPtr window, IntPtr parameter)
        {
            uint owner;
            GetWindowThreadProcessId(window, out owner);
            if (owner != processId || !IsWindowVisible(window)) return true;
            var name = new StringBuilder(128);
            GetClassName(window, name, name.Capacity);
            if (!name.ToString().StartsWith("WindowsForms10.Window.20008.", StringComparison.Ordinal))
                return true;
            inspect(window, parameter);
            return true;
        }, IntPtr.Zero);
        return rows;
    }

    private static void FindRosters(Node node, List<Dictionary<string, string>> rows, int depth,
        string vehicle, string driver, List<Node> matches)
    {
        if ((node.Role == 9 || node.Role == Table) && ReadRoster(node, rows, vehicle, driver, matches)) return;
        if (depth >= 6 || node.Role == Cell) return;
        foreach (Node child in node.Children()) FindRosters(child, rows, depth + 1, vehicle, driver, matches);
    }

    private static bool ReadRoster(Node table, List<Dictionary<string, string>> rows,
        string vehicle, string driver, List<Node> matches)
    {
        var sections = new List<Node>();
        bool hasRosterHeader = false;
        foreach (Node section in table.Children())
        {
            if (section.Role == 28)
            {
                var headers = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (Node header in section.Children())
                    if (header.Role == 25) headers.Add(header.Name.Trim());
                hasRosterHeader |= Array.TrueForAll(DriverColumns, headers.Contains);
            }
            if (section.Role == 10 || section.Role == 20) sections.Add(section);
        }
        if (!hasRosterHeader) return false;
        var roster = new List<Dictionary<string, string>>();
        foreach (Node section in sections)
        {
            foreach (Node row in section.Children())
            {
                if (row.Role != 34 && row.Role != 28) continue;
                var fields = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                Node vehicleCell = null;
                foreach (Node cell in row.Children())
                {
                    if (cell.Role != Cell) continue;
                    foreach (string column in DriverColumns)
                        if (MatchesColumn(cell.Name, column))
                        {
                            fields[column] = cell.Value.Trim();
                            if (column == "Car #") vehicleCell = cell;
                            break;
                        }
                }
                if (vehicleCell == null || !vehicleCell.IsVisible || fields.Count != DriverColumns.Length
                    || fields["Car #"] == "" || fields["Driver Name"] == "") continue;
                roster.Add(fields);
                if (matches != null && String.Equals(fields["Car #"], vehicle, StringComparison.OrdinalIgnoreCase)
                    && String.Equals(NormalizeDriver(fields["Driver Name"]), NormalizeDriver(driver),
                        StringComparison.OrdinalIgnoreCase))
                    matches.Add(vehicleCell);
            }
        }
        rows.AddRange(roster);
        return true;
    }

    private static string NormalizeDriver(string name)
    {
        return Regex.Replace(name.Trim(), @"[^\p{L}\p{N}]+", " ").Trim();
    }

    public static bool ActivateDriver(uint processId, IntPtr mainWindow, string tripId, string vehicle, string driver)
    {
        if (!TripId.IsMatch(tripId) || String.IsNullOrWhiteSpace(vehicle) || String.IsNullOrWhiteSpace(driver))
            return false;
        var routes = Read(mainWindow, tripId);
        if (routes.Count != 1 || routes[0]["trip_row_selected"] != "yes"
            || routes[0]["vehicle_cell_visible"] != "yes" || routes[0]["Veh#"] != "")
            return false;
        var cells = new List<Node>();
        ScanDriverPicker(processId, vehicle, driver, cells);
        if (cells.Count != 1 || !cells[0].IsVisible
            || !String.Equals(cells[0].DefaultAction, "Activate", StringComparison.Ordinal))
            return false;
        cells[0].Activate();
        return true;
    }

    public static bool OpenVehiclePicker(uint processId, IntPtr mainWindow, string tripId)
    {
        if (!TripId.IsMatch(tripId) || ReadDriverPicker(processId).Count != 0) return false;
        var cells = new List<Node>();
        var routes = Read(mainWindow, tripId, cells);
        if (routes.Count != 1 || cells.Count != 1 || routes[0]["Veh#"] != ""
            || !cells[0].IsVisible)
            return false;
        if (String.Equals(cells[0].DefaultAction, "Activate", StringComparison.Ordinal))
        {
            cells[0].Activate();
            return true;
        }
        if (routes[0]["trip_row_selected"] != "yes" || GetForegroundWindow() != mainWindow) return false;
        int[] box = Array.ConvertAll(routes[0]["vehicle_cell_location"].Split(','), Int32.Parse);
        if (box[2] < 18 || box[3] < 12) return false;
        var point = new Point { X = box[0] + box[2] - 9, Y = box[1] + box[3] / 2 };
        uint owner;
        GetWindowThreadProcessId(WindowFromPoint(point), out owner);
        Point previous;
        if (owner != processId || !GetCursorPos(out previous) || !SetCursorPos(point.X, point.Y)) return false;
        try
        {
            if (GetForegroundWindow() != mainWindow) return false;
            mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero);
            mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
        }
        finally { SetCursorPos(previous.X, previous.Y); }
        return true;
    }

    public static bool RevealTrip(IntPtr mainWindow, string tripId)
    {
        if (!TripId.IsMatch(tripId)) return false;
        var cells = new List<Node>();
        var routes = Read(mainWindow, tripId, cells);
        if (routes.Count != 1 || cells.Count != 1 || routes[0]["Veh#"] != "") return false;
        cells[0].Select();
        return true;
    }

    public static bool ScrollToTrip(uint processId, IntPtr mainWindow, string tripId)
    {
        if (!TripId.IsMatch(tripId)) return false;
        var routes = Read(mainWindow, tripId);
        if (routes.Count != 1 || routes[0]["Veh#"] != "") return false;
        var route = routes[0];
        if (route["vehicle_cell_visible"] == "yes") return true;
        int index = Int32.Parse(route["trip_row_index"]);
        int first = Int32.Parse(route["first_visible_row"]);
        int last = Int32.Parse(route["last_visible_row"]);
        if (first < 0 || (first <= index && index <= last)) return false;
        int[] box = Array.ConvertAll(route["table_location"].Split(','), Int32.Parse);
        if (box[2] < 100 || box[3] < 100) return false;
        var point = new Point { X = box[0] + box[2] / 2, Y = box[1] + box[3] / 2 };
        if (GetForegroundWindow() != mainWindow) SetForegroundWindow(mainWindow);
        uint owner;
        IntPtr target = WindowFromPoint(point);
        GetWindowThreadProcessId(target, out owner);
        if (owner != processId) return false;
        int delta = index < first ? 120 : -120;
        if (GetForegroundWindow() != mainWindow)
            return PostMessage(target, 0x020a, new IntPtr(delta << 16),
                new IntPtr((point.X & 0xffff) | (point.Y << 16)));
        Point previous;
        if (!GetCursorPos(out previous) || !SetCursorPos(point.X, point.Y)) return false;
        try { mouse_event(0x800, 0, 0, delta, UIntPtr.Zero); }
        finally { SetCursorPos(previous.X, previous.Y); }
        return true;
    }

    private static void ReadTable(Node table, List<Dictionary<string, string>> rows, string filter, List<Node> vehicleCells)
    {
        int before = rows.Count;
        int index = 0;
        int firstVisible = -1;
        int lastVisible = -1;
        foreach (Node section in table.Children())
        {
            // MSAA reports the table body as CLIENT and trip rows as LISTITEM.
            if (section.Role != 10) continue;
            foreach (Node row in section.Children())
            {
                if (row.Role != 34) continue;
                if (!String.IsNullOrEmpty(filter) && row.IsVisible)
                {
                    if (firstVisible < 0) firstVisible = index;
                    lastVisible = index;
                }
                int count = rows.Count;
                ReadRow(row, rows, filter, vehicleCells);
                if (rows.Count != count && !String.IsNullOrEmpty(filter))
                    rows[count]["trip_row_index"] = index.ToString();
                index++;
            }
        }
        for (int i = before; i < rows.Count && !String.IsNullOrEmpty(filter); i++)
        {
            rows[i]["table_location"] = table.Location();
            rows[i]["first_visible_row"] = firstVisible.ToString();
            rows[i]["last_visible_row"] = lastVisible.ToString();
        }
    }

    private static void ReadRow(Node row, List<Dictionary<string, string>> rows, string filter, List<Node> vehicleCells)
    {
        var fields = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        string tripId = null;
        Node vehicleCell = null;
        foreach (Node cell in row.Children())
        {
            if (cell.Role != Cell) continue;
            string value = cell.Value.Trim();
            if (TripId.IsMatch(value))
            {
                if (tripId != null && tripId != value) return;
                tripId = value;
                continue;
            }
            string name = cell.Name;
            foreach (string column in Columns)
                if (MatchesColumn(name, column))
                {
                    if (fields.ContainsKey(column)) return;
                    fields.Add(column, value);
                    if (column == "Veh#") vehicleCell = cell;
                    break;
                }
        }
        if (tripId == null || vehicleCell == null || !fields.ContainsKey("LPU")) return;
        if (!String.IsNullOrEmpty(filter))
        {
            if (!String.Equals(tripId, filter, StringComparison.Ordinal)) return;
            fields.Add("vehicle_cell_visible", vehicleCell.IsVisible ? "yes" : "no");
            fields.Add("vehicle_cell_has_action", vehicleCell.HasAction ? "yes" : "no");
            fields.Add("vehicle_cell_location", vehicleCell.Location());
            fields.Add("trip_row_location", row.Location());
            fields.Add("trip_row_selected", row.IsSelected || vehicleCell.IsSelected ? "yes" : "no");
            if (vehicleCells != null) vehicleCells.Add(vehicleCell);
        }
        fields.Add("trip_id", tripId);
        rows.Add(fields);
    }

    private static bool MatchesColumn(string name, string column)
    {
        return name.Equals(column, StringComparison.OrdinalIgnoreCase)
            || name.StartsWith(column + " ", StringComparison.OrdinalIgnoreCase)
            || name.StartsWith(column + ",", StringComparison.OrdinalIgnoreCase)
            || name.StartsWith(column + ":", StringComparison.OrdinalIgnoreCase);
    }
}
