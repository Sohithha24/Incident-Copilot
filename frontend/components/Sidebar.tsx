"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const nav = [
  { href: "/", label: "Dashboard", icon: "◆" },
  { href: "/analyze", label: "Analyze", icon: "▸" },
  { href: "/history", label: "History", icon: "☰" },
  { href: "/postmortems", label: "Postmortems", icon: "◇" },
  { href: "/monitoring", label: "Monitoring", icon: "◎" },
];

export function Sidebar() {
  const pathname = usePathname();

  return (
    <aside className="fixed left-0 top-0 z-40 h-screen w-64 border-r border-zinc-800 bg-zinc-950/95 backdrop-blur">
      <div className="flex h-16 items-center border-b border-zinc-800 px-6">
        <Link href="/" className="text-lg font-semibold tracking-tight text-white">
          Incident Copilot
        </Link>
      </div>
      <nav className="space-y-1 p-3">
        {nav.map((item) => {
          const active =
            item.href === "/"
              ? pathname === "/"
              : pathname.startsWith(item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              className={`flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors ${
                active
                  ? "bg-emerald-500/15 text-emerald-400"
                  : "text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100"
              }`}
            >
              <span className="w-4 text-center opacity-80">{item.icon}</span>
              {item.label}
            </Link>
          );
        })}
      </nav>
      <div className="absolute bottom-0 left-0 right-0 border-t border-zinc-800 p-4">
        <p className="text-xs text-zinc-600">RAG + Claude · FastAPI</p>
      </div>
    </aside>
  );
}
