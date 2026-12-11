import {
  Activity,
  AlertTriangle,
  Cpu,
  LayoutDashboard,
  Map as MapIcon,
  Network,
  Radio,
  Video,
} from "lucide-react";

export type NavSection =
  | "all"
  | "cameras"
  | "overview"
  | "intersections"
  | "visualization"
  | "emergency"
  | "signals"
  | "activity";

interface SidebarProps {
  activeSection: NavSection;
  onSelectSection: (section: NavSection) => void;
  activeEmergencyCount: number;
  cityName: string;
}

const NAV_ITEMS: { id: NavSection; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "all", label: "Operations Center", icon: LayoutDashboard },
  { id: "cameras", label: "Live Camera Feed", icon: Video },
  { id: "intersections", label: "Intersections (6)", icon: Network },
  { id: "visualization", label: "Traffic Map & Charts", icon: MapIcon },
  { id: "emergency", label: "Emergency & V2V", icon: AlertTriangle },
  { id: "signals", label: "Adaptive Signals", icon: Cpu },
  { id: "activity", label: "System Activity", icon: Activity },
];

export function Sidebar({
  activeSection,
  onSelectSection,
  activeEmergencyCount,
  cityName,
}: SidebarProps) {
  return (
    <aside className="sidebar">
      <div className="sidebar-brand">
        <div className="brand-icon">
          <Radio size={20} />
        </div>
        <div>
          <div className="brand-title">SmartTraffic AI</div>
          <div className="brand-subtitle">{cityName || "MetroGrid-6"} Ops</div>
        </div>
      </div>

      <nav className="sidebar-nav" aria-label="Dashboard navigation">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activeSection === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`nav-item ${isActive ? "active" : ""}`}
              onClick={() => onSelectSection(item.id)}
            >
              <Icon size={17} />
              <span style={{ flex: 1 }}>{item.label}</span>
              {item.id === "emergency" && activeEmergencyCount > 0 && (
                <span
                  className="badge"
                  style={{
                    backgroundColor: "rgba(239, 68, 68, 0.22)",
                    color: "#fca5a5",
                    border: "1px solid rgba(239, 68, 68, 0.4)",
                  }}
                >
                  {activeEmergencyCount}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="sidebar-footer">
        <div>Simulation &amp; Telemetry UI</div>
        <div className="mono">6 Intersections · 14 Edges</div>
      </div>
    </aside>
  );
}
