import { useEffect, useState, type ComponentType, type ReactNode } from "react";

import { HealthAlert, HealthStatus, useHealth } from "./components/Health";
import {
  ChatIcon,
  CloseIcon,
  FolderIcon,
  IndexIcon,
  LogoMark,
  MenuIcon,
  MonitorIcon,
  MoonIcon,
  PlusIcon,
  StackIcon,
  SunIcon,
  TagIcon,
  UsersIcon,
} from "./components/Icons";
import { useTheme, type Theme } from "./components/theme";
import type { CurrentUser } from "./api/types";
import { ChangePasswordDialog } from "./features/auth/ChangePasswordDialog";
import { SignInPage } from "./features/auth/SignInPage";
import { AuthProvider, useAuth } from "./features/auth/useAuth";
import { ChatPage, type ChatPrefill, type HistoryItem } from "./features/chat/ChatPage";
import { turnElementId } from "./features/chat/ChatTurn";
import { IngestPage } from "./features/ingest/IngestPage";
import { DocumentsPage } from "./features/library/DocumentsPage";
import { ReleaseNotesPage } from "./features/releases/ReleaseNotesPage";
import { TagsPage } from "./features/tags/TagsPage";
import { TagsProvider } from "./features/tags/useTags";
import { UsersPage } from "./features/users/UsersPage";

// One tab per area of the app. The current tab lives in the URL hash (#chat, #documents, ...), so it survives a
// reload and the built app is just index.html: no client-side routes can collide with API paths like /chat.
// `adminOnly` tabs are shown to administrators only (the server refuses their actions to anyone else anyway).
export const TABS = [
  { id: "chat", label: "Chat", adminOnly: false },
  { id: "versions", label: "Release notes", adminOnly: false },
  { id: "documents", label: "Documents", adminOnly: false },
  { id: "tags", label: "Tags", adminOnly: true },
  { id: "ingestion", label: "Ingestion", adminOnly: true },
  { id: "users", label: "Users", adminOnly: true },
] as const;

type Tab = (typeof TABS)[number];
type TabId = Tab["id"];

const ICONS: Record<TabId, ComponentType> = {
  chat: ChatIcon,
  documents: FolderIcon,
  versions: TagIcon,
  tags: StackIcon,
  ingestion: IndexIcon,
  users: UsersIcon,
};

/** The tabs a user with this role sees. */
export function tabsFor(role: string): Tab[] {
  return TABS.filter((tab) => !tab.adminOnly || role === "admin");
}

const THEMES: Array<{ value: Theme; label: string; icon: ComponentType }> = [
  { value: "system", label: "System", icon: MonitorIcon },
  { value: "light", label: "Light", icon: SunIcon },
  { value: "dark", label: "Dark", icon: MoonIcon },
];

function tabFromHash(tabs: Tab[]): TabId {
  const id = window.location.hash.slice(1);
  return tabs.find((tab) => tab.id === id)?.id ?? "chat";
}

export function App() {
  return (
    <AuthProvider>
      <AuthGate />
    </AuthProvider>
  );
}

/** Nothing of the app (and none of its requests) until the server confirms who is signed in. */
function AuthGate() {
  const { state, recheck } = useAuth();
  if (state.kind === "checking") {
    return (
      <main className="signin" aria-busy="true">
        <p className="signin-checking" role="status">Checking your session…</p>
      </main>
    );
  }
  if (state.kind === "error") {
    return (
      <main className="signin">
        <div className="signin-card">
          <div className="banner banner-warn" role="alert">
            <div className="banner-body">
              <strong>Can't check your session.</strong>
              <p>{state.message}</p>
            </div>
          </div>
          <button type="button" className="button button-primary" onClick={recheck}>
            Try again
          </button>
        </div>
      </main>
    );
  }
  if (state.kind === "signed-out") return <SignInPage sessionEnded={state.sessionEnded} />;
  // Keyed by user: someone else signing in on this browser starts with a fresh app, not the last user's screens.
  return <AppShell key={state.user.username} user={state.user} />;
}

function AppShell({ user }: { user: CurrentUser }) {
  const { signOut } = useAuth();
  const [signOutProblem, setSignOutProblem] = useState<string | null>(null);
  const [changingPassword, setChangingPassword] = useState(false);
  const isAdmin = user.role === "admin";
  const tabs = tabsFor(user.role);
  const [current, setCurrent] = useState<TabId>(() => tabFromHash(tabs));
  const [prefill, setPrefill] = useState<ChatPrefill | null>(null);
  const [chatSession, setChatSession] = useState(0); // a new value starts a fresh conversation
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [menuOpen, setMenuOpen] = useState(false);
  const [theme, setTheme] = useTheme();
  const health = useHealth();

  useEffect(() => {
    const onHashChange = () => {
      setCurrent(tabFromHash(tabsFor(user.role)));
      setMenuOpen(false);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [user.role]);

  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setMenuOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  const askInChat = (question: string, version: string) => {
    setPrefill({ id: Date.now(), question, version });
    window.location.hash = "#chat";
  };

  const newChat = () => {
    setChatSession((n) => n + 1);
    setHistory([]);
    setPrefill(null);
    setMenuOpen(false);
    window.location.hash = "#chat";
  };

  const showTurn = (id: number) => {
    window.location.hash = "#chat";
    setMenuOpen(false);
    setTimeout(() => document.getElementById(turnElementId(id))?.scrollIntoView?.({ block: "start", behavior: "smooth" }), 0);
  };

  const tab = tabs.find((t) => t.id === current) ?? tabs[0];
  const model = health.state.kind === "ok" ? (health.state.health.llm_model ?? null) : null;

  const leave = () => {
    setSignOutProblem(null);
    signOut().catch(() => setSignOutProblem("Couldn't sign out: the server can't be reached. You are still signed in."));
  };

  // Every section stays mounted while another tab is open, so a pending answer, a running ingestion job's polling
  // and their results survive tab switches.
  const panels: Record<TabId, ReactNode> = {
    chat: <ChatPage key={chatSession} prefill={prefill} onHistoryChange={setHistory} />,
    documents: <DocumentsPage active={current === "documents"} canManage={isAdmin} />,
    versions: <ReleaseNotesPage onAsk={askInChat} />,
    tags: <TagsPage canEdit={isAdmin} />,
    ingestion: <IngestPage />,
    users: <UsersPage active={current === "users"} currentUsername={user.username} />,
  };

  return (
    <TagsProvider>
    <div className={menuOpen ? "app menu-open" : "app"}>
      <aside className="sidebar" id="sidebar" aria-label="Main menu">
        <div className="sidebar-top">
          <div className="brand">
            <LogoMark />
            <span className="brand-text">
              <span className="brand-name">Docs Assistant</span>
              <span className="brand-sub">for OpenText Content Suite</span>
            </span>
          </div>
          <button type="button" className="icon-button menu-close" onClick={() => setMenuOpen(false)} aria-label="Close menu">
            <CloseIcon />
          </button>
        </div>

        <button type="button" className="button button-primary new-chat" onClick={newChat}>
          <PlusIcon />
          New chat
        </button>

        <nav className="nav" role="tablist" aria-label="Sections" aria-orientation="vertical">
          {tabs.map((t) => {
            const Icon = ICONS[t.id];
            return (
              <a
                key={t.id}
                href={`#${t.id}`}
                role="tab"
                id={`tab-${t.id}`}
                aria-selected={t.id === current}
                aria-controls={`panel-${t.id}`}
                className={t.id === current ? "nav-item nav-current" : "nav-item"}
              >
                <Icon />
                <span>{t.label}</span>
              </a>
            );
          })}
        </nav>

        {history.length > 0 && (
          <div className="recent">
            <h2 className="sidebar-heading">This session</h2>
            <ul>
              {/* Every question, newest first; a long list scrolls (see .recent ul in styles.css). */}
              {[...history]
                .reverse()
                .map((item) => (
                  <li key={item.id}>
                    <button type="button" className="recent-item" onClick={() => showTurn(item.id)} title={item.question}>
                      {item.question}
                    </button>
                  </li>
                ))}
            </ul>
          </div>
        )}

        <div className="sidebar-foot">
          <div className="account">
            <span className="account-avatar" aria-hidden="true">
              {user.display_name.trim().charAt(0).toUpperCase() || "?"}
            </span>
            <span className="account-text">
              <span className="account-name" title={user.display_name}>{user.display_name}</span>
              <span className="account-detail">
                {user.username}
                {user.role === "admin" ? " · admin" : ""}
              </span>
            </span>
            <button type="button" className="button button-ghost button-small" onClick={leave}>
              Sign out
            </button>
          </div>
          <button type="button" className="link-button account-password" onClick={() => setChangingPassword(true)}>
            Change password
          </button>
          {signOutProblem && (
            <p className="field-problem" role="alert">
              {signOutProblem}
            </p>
          )}
          <HealthStatus state={health.state} onRecheck={health.recheck} />
          <div className="theme-switch" role="radiogroup" aria-label="Theme">
            {THEMES.map(({ value, label, icon: Icon }) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={theme === value}
                className={theme === value ? "theme-option theme-current" : "theme-option"}
                onClick={() => setTheme(value)}
                title={label}
              >
                <Icon />
                <span className="sr-only">{label}</span>
              </button>
            ))}
          </div>
        </div>
      </aside>

      <div className="backdrop" onClick={() => setMenuOpen(false)} aria-hidden="true" />
      {changingPassword && (
        <ChangePasswordDialog username={user.username} onClose={() => setChangingPassword(false)} />
      )}

      <div className="main">
        <header className="topbar">
          <button
            type="button"
            className="icon-button menu-open-button"
            onClick={() => setMenuOpen(true)}
            aria-label="Open menu"
            aria-expanded={menuOpen}
            aria-controls="sidebar"
          >
            <MenuIcon />
          </button>
          <h1>{tab.label}</h1>
          {model && (
            <span className="model-chip" title="Chat model answering your questions">
              <span className="model-dot" aria-hidden="true" />
              {model}
            </span>
          )}
        </header>

        <div className="content">
          <HealthAlert state={health.state} onRecheck={health.recheck} />
          {tabs.map((t) => (
            <section
              key={t.id}
              id={`panel-${t.id}`}
              role="tabpanel"
              aria-labelledby={`tab-${t.id}`}
              className={`panel panel-${t.id}`}
              hidden={t.id !== current}
            >
              {panels[t.id]}
            </section>
          ))}
        </div>
      </div>
    </div>
    </TagsProvider>
  );
}
