import Bell from "@lucide/svelte/icons/bell";
import BookOpen from "@lucide/svelte/icons/book-open";
import Brush from "@lucide/svelte/icons/brush";
import Calendar from "@lucide/svelte/icons/calendar";
import ChartLine from "@lucide/svelte/icons/chart-line";
import Cloud from "@lucide/svelte/icons/cloud";
import Cog from "@lucide/svelte/icons/cog";
import Compass from "@lucide/svelte/icons/compass";
import CreditCard from "@lucide/svelte/icons/credit-card";
import Database from "@lucide/svelte/icons/database";
import Download from "@lucide/svelte/icons/download";
import FileText from "@lucide/svelte/icons/file-text";
import Globe from "@lucide/svelte/icons/globe";
import KeyRound from "@lucide/svelte/icons/key-round";
import Layers from "@lucide/svelte/icons/layers";
import LayoutDashboard from "@lucide/svelte/icons/layout-dashboard";
import Lock from "@lucide/svelte/icons/lock";
import MapIcon from "@lucide/svelte/icons/map";
import MessageCircle from "@lucide/svelte/icons/message-circle";
import Microscope from "@lucide/svelte/icons/microscope";
import Plug from "@lucide/svelte/icons/plug";
import Search from "@lucide/svelte/icons/search";
import ShoppingCart from "@lucide/svelte/icons/shopping-cart";
import Smartphone from "@lucide/svelte/icons/smartphone";
import Terminal from "@lucide/svelte/icons/terminal";
import Users from "@lucide/svelte/icons/users";
import Workflow from "@lucide/svelte/icons/workflow";

export const AREA_ICONS: Record<string, typeof Layers> = {
	bell: Bell,
	"book-open": BookOpen,
	brush: Brush,
	calendar: Calendar,
	"chart-line": ChartLine,
	cloud: Cloud,
	cog: Cog,
	compass: Compass,
	"credit-card": CreditCard,
	database: Database,
	download: Download,
	"file-text": FileText,
	globe: Globe,
	"key-round": KeyRound,
	"layout-dashboard": LayoutDashboard,
	lock: Lock,
	map: MapIcon,
	"message-circle": MessageCircle,
	microscope: Microscope,
	plug: Plug,
	search: Search,
	"shopping-cart": ShoppingCart,
	smartphone: Smartphone,
	terminal: Terminal,
	users: Users,
	workflow: Workflow,
};

export const areaIcon = (name: string): typeof Layers =>
	AREA_ICONS[name] ?? Layers;
