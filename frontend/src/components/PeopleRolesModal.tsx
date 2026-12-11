import React, { useEffect, useState } from 'react';
import { X, Users, Plus, Edit3, Check, Mic, Shield } from 'lucide-react';
import { api } from '../api';
import { PersonProfile } from '../types';

interface Props {
  onClose: () => void;
}

export const PeopleRolesModal: React.FC<Props> = ({ onClose }) => {
  const [people, setPeople] = useState<PersonProfile[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editRole, setEditRole] = useState('');
  const [editAuthority, setEditAuthority] = useState<'lead' | 'owner' | 'member'>('member');
  const [editDomains, setEditDomains] = useState('');
  const [showAdd, setShowAdd] = useState(false);
  const [newName, setNewName] = useState('');
  const [newRole, setNewRole] = useState('');
  const [newAuthority, setNewAuthority] = useState<'lead' | 'owner' | 'member'>('member');
  const [newDomains, setNewDomains] = useState('');
  const [error, setError] = useState<string | null>(null);

  const loadPeople = async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await api.listPeople();
      setPeople(list);
    } catch (err: any) {
      setError(err.message || 'Failed to load workspace people');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPeople();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const startEdit = (p: PersonProfile) => {
    setEditingId(p.id);
    setEditRole(p.role);
    setEditAuthority(p.authority_level);
    setEditDomains(p.owned_domains.join(', '));
  };

  const handleSaveEdit = async (personId: string) => {
    setError(null);
    try {
      const domains = editDomains
        .split(',')
        .map((d) => d.trim())
        .filter(Boolean);
      const updated = await api.updatePerson(personId, {
        role: editRole.trim() || 'Contributor',
        authority_level: editAuthority,
        owned_domains: domains,
      });
      setPeople((prev) => prev.map((p) => (p.id === personId ? updated : p)));
      setEditingId(null);
    } catch (err: any) {
      setError(err.message || 'Failed to update role');
    }
  };

  const handleAddPerson = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setError(null);
    try {
      const domains = newDomains
        .split(',')
        .map((d) => d.trim())
        .filter(Boolean);
      const created = await api.upsertPerson({
        name: newName.trim(),
        role: newRole.trim() || 'Contributor',
        authority_level: newAuthority,
        owned_domains: domains,
      });
      setPeople((prev) => {
        const exists = prev.some((p) => p.id === created.id);
        return exists ? prev.map((p) => (p.id === created.id ? created : p)) : [...prev, created];
      });
      setNewName('');
      setNewRole('');
      setNewDomains('');
      setNewAuthority('member');
      setShowAdd(false);
    } catch (err: any) {
      setError(err.message || 'Failed to add member');
    }
  };

  const filtered = people.filter((p) => {
    const q = query.trim().toLowerCase();
    if (!q) return true;
    return (
      p.name.toLowerCase().includes(q) ||
      p.role.toLowerCase().includes(q) ||
      p.owned_domains.some((d) => d.toLowerCase().includes(q))
    );
  });

  const authorityBadge = (level: string) => {
    if (level === 'lead') return 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30';
    if (level === 'owner') return 'bg-sky-500/15 text-sky-300 border-sky-500/30';
    return 'bg-white/[0.04] text-zinc-400 border-white/[0.08]';
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4 animate-in fade-in duration-100"
      onClick={onClose}
    >
      <div
        className="bg-[#0a0a0c] border border-white/[0.1] rounded-[10px] w-full max-w-4xl max-h-[86vh] flex flex-col shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-6 py-4 border-b border-white/[0.08] flex items-center justify-between bg-[#050507]">
          <div className="flex items-center space-x-2.5">
            <Users className="w-4 h-4 text-sky-400" />
            <h2 className="text-sm font-semibold text-zinc-100 tracking-tight">
              People, roles &amp; domain ownership
            </h2>
            <span className="font-mono text-[10px] tabular-nums text-zinc-400 bg-white/[0.04] px-1.5 py-0.5 rounded-[4px]">
              {filtered.length} members
            </span>
          </div>

          <div className="flex items-center space-x-2">
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter name, role, domain..."
              className="bg-[#000000] border border-white/[0.08] rounded-[6px] px-2.5 py-1 text-xs text-zinc-200 placeholder:text-zinc-500 outline-none focus:border-white/[0.2] w-48"
            />
            <button
              onClick={() => setShowAdd((v) => !v)}
              className="px-2.5 py-1 text-xs bg-zinc-100 hover:bg-white text-zinc-950 rounded-[6px] font-medium flex items-center space-x-1 transition"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>Add role</span>
            </button>
            <button
              onClick={onClose}
              className="p-1.5 text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.04] rounded-[5px] transition-colors flex items-center space-x-1"
            >
              <X className="w-4 h-4" />
              <kbd className="hidden sm:inline-block text-[10px] font-mono text-zinc-500 bg-white/[0.06] px-1.5 py-0.5 rounded-[4px] select-none ml-1">
                ESC
              </kbd>
            </button>
          </div>
        </div>

        {error && (
          <div className="px-6 py-2 bg-rose-950/60 border-b border-rose-500/30 text-xs text-rose-300">
            {error}
          </div>
        )}

        {showAdd && (
          <form onSubmit={handleAddPerson} className="px-6 py-3 bg-[#0d0e10] border-b border-white/[0.08] grid grid-cols-1 sm:grid-cols-4 gap-2.5 items-end">
            <div>
              <label className="block text-[10px] font-mono text-zinc-500 mb-1">Name</label>
              <input
                type="text"
                required
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="e.g. Alex"
                className="w-full bg-[#121314] border border-white/[0.1] rounded-[5px] px-2.5 py-1.5 text-xs text-zinc-200 outline-none"
              />
            </div>
            <div>
              <label className="block text-[10px] font-mono text-zinc-500 mb-1">Role / Title</label>
              <input
                type="text"
                value={newRole}
                onChange={(e) => setNewRole(e.target.value)}
                placeholder="e.g. Tech Lead"
                className="w-full bg-[#121314] border border-white/[0.1] rounded-[5px] px-2.5 py-1.5 text-xs text-zinc-200 outline-none"
              />
            </div>
            <div>
              <label className="block text-[10px] font-mono text-zinc-500 mb-1">Owned Domains (comma-sep)</label>
              <input
                type="text"
                value={newDomains}
                onChange={(e) => setNewDomains(e.target.value)}
                placeholder="Database, Auth & Security"
                className="w-full bg-[#121314] border border-white/[0.1] rounded-[5px] px-2.5 py-1.5 text-xs text-zinc-200 outline-none"
              />
            </div>
            <div className="flex items-center space-x-2">
              <select
                value={newAuthority}
                onChange={(e) => setNewAuthority(e.target.value as 'lead' | 'owner' | 'member')}
                className="bg-[#121314] border border-white/[0.1] rounded-[5px] px-2 py-1.5 text-xs text-zinc-200 outline-none flex-1"
              >
                <option value="lead">Lead</option>
                <option value="owner">Owner</option>
                <option value="member">Member</option>
              </select>
              <button
                type="submit"
                className="px-3 py-1.5 bg-indigo-500 hover:bg-indigo-400 text-white rounded-[5px] text-xs font-medium"
              >
                Save
              </button>
            </div>
          </form>
        )}

        <div className="flex-1 overflow-y-auto">
          {loading ? (
            <div className="p-6 text-xs text-zinc-500 font-mono">Loading people &amp; ownership matrix...</div>
          ) : filtered.length === 0 ? (
            <div className="py-16 text-center text-xs text-zinc-500 font-mono">
              No team members registered yet. Ingest a meeting or click &ldquo;Add role&rdquo; to define ownership.
            </div>
          ) : (
            <div className="divide-y divide-white/[0.06]">
              {filtered.map((p) => {
                const isEditing = editingId === p.id;
                return (
                  <div key={p.id} className="px-6 py-4 flex items-start justify-between gap-4 hover:bg-white/[0.02] transition-colors">
                    <div className="space-y-1.5 flex-1 min-w-0">
                      <div className="flex items-center flex-wrap gap-2">
                        <span className="text-[13.5px] font-semibold text-zinc-100">{p.name}</span>
                        <span className={`text-[10px] font-mono lowercase px-1.5 py-0.5 rounded-[4px] border ${authorityBadge(p.authority_level)}`}>
                          {p.authority_level}
                        </span>
                        <span className="text-xs text-zinc-400">{p.role}</span>
                        {p.voiceprint_enrolled && (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 px-1.5 py-0.5 rounded-[4px]">
                            <Mic className="w-2.5 h-2.5" />
                            <span>voiceprint</span>
                          </span>
                        )}
                      </div>

                      {isEditing ? (
                        <div className="pt-2 grid grid-cols-1 sm:grid-cols-3 gap-2">
                          <input
                            type="text"
                            value={editRole}
                            onChange={(e) => setEditRole(e.target.value)}
                            placeholder="Role"
                            className="bg-[#121314] border border-white/[0.15] rounded-[4px] px-2 py-1 text-xs text-zinc-200 outline-none"
                          />
                          <select
                            value={editAuthority}
                            onChange={(e) => setEditAuthority(e.target.value as 'lead' | 'owner' | 'member')}
                            className="bg-[#121314] border border-white/[0.15] rounded-[4px] px-2 py-1 text-xs text-zinc-200 outline-none"
                          >
                            <option value="lead">Lead (Decision Authority)</option>
                            <option value="owner">Owner</option>
                            <option value="member">Member</option>
                          </select>
                          <input
                            type="text"
                            value={editDomains}
                            onChange={(e) => setEditDomains(e.target.value)}
                            placeholder="Owned domains (comma separated)"
                            className="bg-[#121314] border border-white/[0.15] rounded-[4px] px-2 py-1 text-xs text-zinc-200 outline-none"
                          />
                        </div>
                      ) : (
                        <div className="flex items-center flex-wrap gap-1.5 pt-0.5">
                          <span className="text-[10px] font-mono text-zinc-500 flex items-center gap-1 mr-1">
                            <Shield className="w-3 h-3" />
                            owns:
                          </span>
                          {p.owned_domains.length === 0 ? (
                            <span className="text-[11px] text-zinc-500 italic">No domain assigned yet</span>
                          ) : (
                            p.owned_domains.map((dom) => (
                              <span
                                key={dom}
                                className="text-[10px] font-mono text-zinc-300 bg-white/[0.04] border border-white/[0.08] px-1.5 py-0.5 rounded-[4px]"
                              >
                                {dom}
                              </span>
                            ))
                          )}
                        </div>
                      )}

                      <div className="flex items-center space-x-3 text-[11px] font-mono tabular-nums text-zinc-500 pt-0.5">
                        <span>{p.decisions_count} decisions</span>
                        <span>·</span>
                        <span className="text-sky-400/90">{p.running_tasks_count} running</span>
                        <span>·</span>
                        <span className="text-emerald-400/90">{p.closed_tasks_count} closed</span>
                        {p.blocked_tasks_count > 0 && (
                          <>
                            <span>·</span>
                            <span className="text-rose-400/90">{p.blocked_tasks_count} blocked</span>
                          </>
                        )}
                      </div>
                    </div>

                    <div className="shrink-0 flex items-center space-x-1.5">
                      {isEditing ? (
                        <>
                          <button
                            onClick={() => setEditingId(null)}
                            className="px-2 py-1 text-xs text-zinc-400 hover:text-zinc-200 bg-white/[0.04] rounded-[5px]"
                          >
                            Cancel
                          </button>
                          <button
                            onClick={() => handleSaveEdit(p.id)}
                            className="px-2.5 py-1 text-xs bg-zinc-100 text-zinc-950 hover:bg-white rounded-[5px] font-medium flex items-center space-x-1"
                          >
                            <Check className="w-3 h-3" />
                            <span>Save</span>
                          </button>
                        </>
                      ) : (
                        <button
                          onClick={() => startEdit(p)}
                          className="px-2.5 py-1 text-xs text-zinc-400 hover:text-zinc-100 bg-white/[0.04] hover:bg-white/[0.08] rounded-[5px] flex items-center space-x-1 transition"
                        >
                          <Edit3 className="w-3 h-3" />
                          <span>Edit role</span>
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
