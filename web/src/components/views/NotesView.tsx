import React, { useEffect, useMemo, useRef, useState } from 'react';
import { PageSignature } from '../ui/SignatureKit';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { useGame } from '../../context/GameContext';
import { t } from '../../i18n';
import { life } from '../../api/life';
import { studio } from '../../api/studio';
import { apiUploadFile } from '@craftlife/core';
import { MATH_PALETTE } from '../../data/mathSymbols';
import { NoteAttachments, attachmentUrl } from '../notes/NoteAttachments';
import {
  Archive, ArchiveRestore, ChevronDown, ChevronRight, Copy, FolderPlus, FolderX,
  Paperclip, Pencil, Pin, Plus, Save, Search, Send, Sigma, Smile, Trash2, Type, X, FileText,
} from 'lucide-react';

const trv = (key: string, vars: Record<string, string | number>, fb: string) =>
  Object.entries(vars).reduce((acc, [k, v]) => acc.split(`{${k}}`).join(String(v)), t(key, fb));

// Set simbol standar untuk menu Σ (parity _insert_symbol — insertPlainText).
const SYMBOLS = [
  '∑', 'π', '√', '∞', '±', '×', '÷', '∫', '≠', '≤', '≥', '≈', '∂', '∆', '∇',
  'α', 'β', 'γ', 'δ', 'θ', 'λ', 'μ', 'σ', 'φ', 'ω', 'Ω', 'Ω',
  '²', '³', 'ⁿ', '₀', '₁', '₂', '₃', '½', '¼', '¾', '°', '€', '£', '¥', '©', '®', '™',
  '→', '←', '↔', '⇒', '✓', '✗', '★', '♥', '☀', '☂', '♫',
];
// Pilihan ikon folder (parity _IconSelectorDialog — grid klik-untuk-pilih).
const FOLDER_ICONS = ['📁', '📂', '📚', '📖', '📝', '🗂️', '💼', '🎓', '🔬', '💡', '🎯', '🧠', '⭐', '❤️', '🔥', '🌱'];
const ZOOM_LEVELS = [50, 75, 90, 100, 110, 125, 150, 200];
const FONT_SIZES = [10, 12, 14, 16, 18, 20, 24, 28, 32];
const DEFAULT_EMOJI = '📁';

type FolderNode = { id: string; name: string; icon: string; parentId: string | null; children: FolderNode[] };

interface NotesViewProps {}
export const NotesView: React.FC<NotesViewProps> = () => {
  const {
    notes, noteFolders, notebooks, noteAttachments, applyLive,
    addNote, updateNote, deleteNote, archiveNote, duplicateNoteItem, reorderNotes,
    addNoteFolder, deleteNoteFolder, updateNoteFolder, duplicateNoteFolder,
    lang, showToast,
  } = useGame();

  // ── Selection state (parity: current_folder_id; -1=Semua, 0=Tanpa Folder) ──
  const [currentFolderId, setCurrentFolderId] = useState<number>(-1);
  const [currentNoteId, setCurrentNoteId] = useState<string | null>(null);
  const [searchText, setSearchText] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  // L01 (v1.7.4): checkpoint collapse/expand — dipulihkan dari localStorage dan
  // disimpan tiap perubahan (local-first, tanpa migrasi skema).
  const [expanded, setExpanded] = useState<Record<string, boolean>>(() => {
    try { const raw = localStorage.getItem('craftlife_notes_folders_v1'); return raw ? JSON.parse(raw) : {}; } catch { return {}; }
  });
  const [folderSearch, setFolderSearch] = useState('');

  // ── Editor state ──
  const [editTitle, setEditTitle] = useState('');
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [zoom, setZoom] = useState(100); // display-only (parity _on_zoom_changed)
  const [fontSize, setFontSize] = useState(16);
  const [fontColor, setFontColor] = useState('#e2e8f0');
  const contentRef = useRef<HTMLDivElement | null>(null);

  // ── Modals / dropdowns ──
  const [showSymbols, setShowSymbols] = useState(false);
  const [symbolTab, setSymbolTab] = useState<string>('sym');
  const [showLatexMenu, setShowLatexMenu] = useState(false);
  const [mathChunks, setMathChunks] = useState<{ raw: string; converted: string }[] | null>(null);
  useEscapeClose(mathChunks !== null, () => setMathChunks(null));
  const [iconPickerFor, setIconPickerFor] = useState<string | null>(null);
  useEscapeClose(iconPickerFor !== null, () => setIconPickerFor(null));
  const [renameFor, setRenameFor] = useState<{ id: string; name: string } | null>(null);
  useEscapeClose(renameFor !== null, () => setRenameFor(null));
  const [fractionFor, setFractionFor] = useState<{ num: string; den: string } | null>(null);
  const [learnPicker, setLearnPicker] = useState(false);
  const [sendingToLearning, setSendingToLearning] = useState(false);
  const sendingToLearningRef = useRef(false);
  const [newFolderName, setNewFolderName] = useState<string | null>(null);

  // ── Folder tree data (parity _load_folder_tree + _populate_tree_items) ──
  const tree = useMemo(() => {
    const nodes = new Map<string, FolderNode>();
    for (const f of noteFolders) nodes.set(String(f.id), { id: String(f.id), name: f.name, icon: f.icon || DEFAULT_EMOJI, parentId: f.parentId ? String(f.parentId) : null, children: [] });
    const roots: FolderNode[] = [];
    for (const n of nodes.values()) {
      if (n.parentId && nodes.has(n.parentId)) nodes.get(n.parentId)!.children.push(n);
      else roots.push(n);
    }
    const sortRec = (list: FolderNode[]) => { list.sort((a, b) => a.name.localeCompare(b.name)); list.forEach((n) => sortRec(n.children)); };
    sortRec(roots);
    return roots;
  }, [noteFolders]);

  // L01: simpan checkpoint collapse/expand tiap berubah.
  useEffect(() => {
    try { localStorage.setItem('craftlife_notes_folders_v1', JSON.stringify(expanded)); } catch { /* storage penuh — abaikan */ }
  }, [expanded]);

  // L01: kumpulkan SEMUA ID folder (rekursif) — dasar Expand/Collapse all yang benar.
  const allFolderIds = useMemo(() => {
    const ids: string[] = [];
    const walk = (list: FolderNode[]) => { for (const n of list) { ids.push(n.id); walk(n.children); } };
    walk(tree);
    return ids;
  }, [tree]);

  // L01: search folder — node tampil bila namanya cocok ATAU punya keturunan yang
  // cocok; selama mencari, semua yang tampil dipaksa terbuka.
  const folderQuery = folderSearch.trim().toLowerCase();
  const folderTree = useMemo(() => {
    if (!folderQuery) return tree;
    const filterRec = (list: FolderNode[]): FolderNode[] =>
      list.map((n) => ({ ...n, children: filterRec(n.children) }))
          .filter((n) => n.name.toLowerCase().includes(folderQuery) || n.children.length > 0);
    return filterRec(tree);
  }, [tree, folderQuery]);

  // Parity _get_all_subfolder_ids (rekursif).
  const subtreeIds = (rootId: string): string[] => {
    const out = [String(rootId)];
    const findNode = (list: FolderNode[]): FolderNode | undefined => {
      for (const n of list) {
        if (n.id === String(rootId)) return n;
        const d = findNode(n.children);
        if (d) return d;
      }
      return undefined;
    };
    const walk = (n: FolderNode) => { for (const c of n.children) { out.push(c.id); walk(c); } };
    const start = findNode(tree);
    if (start) walk(start);
    return out;
  };

  // Parity _load_notes: filter folder (rekursif subfolder) + search + archived.
  const visibleNotes = useMemo(() => {
    let list = notes.filter((n) => (showArchived ? true : !n.isArchived));
    const fid = currentFolderId;
    const s = searchText.trim().toLowerCase();
    if (s) {
      if (fid === -1) { /* semua catatan — tanpa filter folder */ }
      else if (fid === 0) list = list.filter((n) => !n.folderId);
      else list = list.filter((n) => n.folderId && new Set(subtreeIds(String(fid))).has(String(n.folderId)));
      list = list.filter((n) => (n.title || '').toLowerCase().includes(s) || (n.content || '').toLowerCase().includes(s));
    } else {
      if (fid === -1) { /* semua */ }
      else if (fid === 0) list = list.filter((n) => !n.folderId);
      else list = list.filter((n) => n.folderId && new Set(subtreeIds(String(fid))).has(String(n.folderId)));
    }
    // G02: yg disematkan selalu di atas (sort stabil → urutan relatif utuh).
    return [...list].sort((a, b) => Number(!!b.isPinned) - Number(!!a.isPinned));
  }, [notes, currentFolderId, searchText, showArchived, tree]);

  const activeNote = notes.find((n) => String(n.id) === String(currentNoteId)) || null;

  // Load title/content saat ganti note (parity _load_note).
  useEffect(() => {
    setDirty(false);
    if (!activeNote) { setEditTitle(''); if (contentRef.current) contentRef.current.innerHTML = ''; return; }
    setEditTitle(activeNote.title || '');
    if (contentRef.current) contentRef.current.innerHTML = activeNote.content || '';
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentNoteId]);

  // Klik di luar → tutup dropdown simbol/latex.
  const closeDropdowns = () => { setShowSymbols(false); setShowLatexMenu(false); };

  // ── Operasi note (parity) ──
  const handleAddNote = () => {
    // Parity _add_note: folder mengikuti item tree terpilih; -1/0 → tanpa folder.
    const fid = currentFolderId > 0 ? String(currentFolderId) : null;
    addNote(t('notes_default_title', 'Catatan Baru'), '', fid);
  };

  const handleSave = async () => {
    if (!activeNote) return;
    setSaving(true);
    try {
      const html = contentRef.current?.innerHTML ?? '';
      updateNote(activeNote.id, (editTitle.trim() || 'Untitled'), html, activeNote.folderId ?? null);
      setDirty(false);
      showToast('success', t('berhasil_title', 'Berhasil'), t('notes_saved', 'Catatan disimpan!'));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = () => {
    if (!activeNote) return;
    if (!window.confirm(t('notes_delete_confirm', 'Hapus catatan ini?'))) return;
    deleteNote(activeNote.id);
    setCurrentNoteId(null);
  };

  const handleArchiveToggle = () => {
    if (!activeNote) return;
    archiveNote(activeNote.id, !activeNote.isArchived);
  };

  const handleDuplicateNote = () => {
    if (!activeNote) return;
    duplicateNoteItem(activeNote.id);
  };

  // ── P54: lampiran catatan (import tombol / drag-drop / paste) ──
  const ATTACH_EXTS = ['.png', '.jpg', '.jpeg', '.webp', '.gif', '.pdf', '.txt', '.md', '.csv'];
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [uploading, setUploading] = useState(false);

  const insertHtmlAtCursor = (html: string) => {
    try { document.execCommand('insertHTML', false, html); } catch { /* abaikan */ }
    setDirty(true);
  };

  const uploadFiles = async (files: FileList | File[]) => {
    if (!activeNote) {
      showToast('damage', t('msg_error', 'Error'), t('notes_to_learning_no_note', 'Pilih catatan dulu.'));
      return;
    }
    for (const f of Array.from(files)) {
      const ext = '.' + String(f.name.split('.').pop() || '').toLowerCase();
      if (!ATTACH_EXTS.includes(ext)) {
        showToast('info', f.name, t('notes_attach_type_unsupported', 'Jenis file tidak didukung. Gunakan: png/jpg/webp/gif/pdf/txt/md/csv.'));
        continue;
      }
      if (f.size > 5 * 1024 * 1024) {
        showToast('info', f.name, t('notes_attach_too_large', 'Ukuran file maksimal 5 MB.'));
        continue;
      }
      try {
        setUploading(true);
        const r: any = await apiUploadFile('note_attachment', f, { noteId: activeNote.id });
        const att = r?.attachment || r?.result?.attachment;
        if (!att) throw new Error(String(r?.error || 'upload_failed'));
        const url = attachmentUrl(String(att.id));
        const safeName = String(att.fileName || 'file').replace(/"/g, '&quot;').replace(/</g, '&lt;');
        if (att.kind === 'image') {
          insertHtmlAtCursor(`<img src="${url}" alt="${safeName}" style="max-width:100%;border-radius:8px;margin:4px 0" />`);
        } else {
          insertHtmlAtCursor(
            `<a href="${url}" download="${safeName}" style="display:inline-flex;align-items:center;gap:4px;padding:2px 8px;border-radius:8px;background:#0f172a;border:1px solid #334155;color:#67e8f9;font-size:11px;font-weight:700;text-decoration:none">📎 ${safeName}</a>&nbsp;`,
          );
        }
        applyLive(r); // refresh panel lampiran + daftar note
      } catch (e: any) {
        const m = String(e?.message || e);
        if (m.includes('too_large')) showToast('info', f.name, t('notes_attach_too_large', 'Ukuran file maksimal 5 MB.'));
        else if (m.includes('bad_type')) showToast('info', f.name, t('notes_attach_type_unsupported', 'Jenis file tidak didukung. Gunakan: png/jpg/webp/gif/pdf/txt/md/csv.'));
        else showToast('info', f.name, m);
      } finally {
        setUploading(false);
      }
    }
  };

  const deleteAttachment = (id: string) => {
    life.noteAttachmentDelete(id)
      .then((r) => applyLive(r))
      .catch((e) => showToast('info', String(e?.message || e), ''));
  };

  // ── Folder ops (parity menu konteks tree) ──
  const handleAddFolder = () => { setNewFolderName(''); };
  const confirmDeleteFolder = (f: FolderNode) => {
    if (!window.confirm(t('notes_folder_delete_confirm', 'Hapus folder beserta isinya?'))) return;
    deleteNoteFolder(f.id);
    if (String(currentFolderId) === f.id) setCurrentFolderId(-1);
  };

  // ── Editor formatting (parity format toolbar) ──
  const exec = (cmd: string, value?: string) => {
    contentRef.current?.focus();
    try { document.execCommand(cmd, false, value); } catch { /* browser lama */ }
    setDirty(true);
  };
  const insertHtmlAtCaret = (html: string) => {
    contentRef.current?.focus();
    try {
      if (!document.execCommand('insertHTML', false, html)) insertTextFallback(html);
    } catch { insertTextFallback(html); }
    setDirty(true);
  };
  const insertTextFallback = (text: string) => { document.execCommand('insertText', false, text); setDirty(true); };

  const selectionText = () => window.getSelection()?.toString() || '';
  const editorPlainText = () => contentRef.current?.innerText ?? '';
  const setEditorHtml = (html: string) => { if (contentRef.current) { contentRef.current.innerHTML = html; setDirty(true); } };

  // LaTeX via server (mathtools) — parity _latex_*.
  const latexConvertSelection = async () => {
    const sel = selectionText();
    if (!sel.trim()) { showToast('info', t('notes_math_preview_title', 'Pratinjau Matematika'), t('notes_math_none', 'Tidak ada rumus LaTeX.')); return; }
    const r = await life.previewMath(sel).catch(() => null);
    const conv = r?.result?.preview;
    if (!conv) { showToast('info', t('notes_math_preview_title', 'Pratinjau Matematika'), t('notes_math_none', 'Tidak ada rumus LaTeX.')); return; }
    insertTextFallback(conv);
    showToast('success', t('notes_math_preview_title', 'Pratinjau Matematika'), t('notes_math_converted', 'Dikonversi ke unicode!'));
  };
  const latexConvertAll = async () => {
    const full = editorPlainText();
    if (!full.trim()) { showToast('info', t('notes_math_preview_title', 'Pratinjau Matematika'), t('notes_math_none', 'Tidak ada rumus LaTeX.')); return; }
    const r = await life.previewMath(full).catch(() => null);
    const conv = r?.result?.preview;
    if (!conv) return;
    // Convert-all mengganti seluruh plain text (parity setPlainText).
    setEditorHtml(conv.replace(/</g, '&lt;').replace(/\n/g, '<br>'));
    showToast('success', t('notes_math_preview_title', 'Pratinjau Matematika'), t('notes_math_converted', 'Dikonversi ke unicode!'));
  };
  const latexPreview = async () => {
    const full = editorPlainText();
    const r = await life.mathChunks(full).catch(() => null);
    const chunks = r?.result?.chunks;
    if (!Array.isArray(chunks) || !chunks.length) {
      showToast('info', t('notes_math_preview_title', 'Pratinjau Matematika'), t('notes_math_none', 'Tidak ada rumus LaTeX.'));
      return;
    }
    setMathChunks(chunks);
  };
  const insertFraction = () => {
    const sel = selectionText();
    if (sel.trim()) {
      // parity: seleksi jadi pembilang, penyebut 'b'.
      insertHtmlAtCaret(`<span style="font-size:${fontSize}px;color:${fontColor};"><sup>${sel.trim()}</sup>/<sub>b</sub></span> `);
      return;
    }
    setFractionFor({ num: '', den: '' });
  };

  // ── Send to learning (parity _send_to_learning) ──
  const handleSendToLearning = async (notebookId: string) => {
    if (!activeNote) { showToast('damage', t('msg_error', 'Error'), t('notes_to_learning_no_note', 'Pilih catatan dulu.')); return; }
    if (sendingToLearningRef.current) return;
    sendingToLearningRef.current = true;
    setSendingToLearning(true);
    const title = editTitle || activeNote.title || 'Note';
    const text = editorPlainText().trim();
    try {
      const response = await studio.addRichNoteSource(notebookId, String(activeNote.id), title, text, contentRef.current?.innerHTML ?? '');
      const result = response?.result ?? response;
      if (response?.ok === false || result?.ok !== true) throw new Error(String(result?.msg || 'transfer_failed'));
      applyLive(response);
      setLearnPicker(false);
      showToast('success', t('berhasil_title', 'Berhasil'), t('notes_to_learning_done', 'Dikirim ke Learning!'));
    } catch (error) {
      const code = String((error as Error)?.message || '');
      const known = ['rich_note_too_large', 'rich_note_attachment_too_large', 'rich_note_attachment_unavailable', 'rich_note_image_unavailable', 'rich_note_image_unsupported', 'rich_note_unavailable', 'rich_note_invalid'];
      showToast('damage', t('msg_error', 'Error'), known.includes(code) ? t(code, t('d02_transfer_failed', 'Transfer failed. Please try again.')) : t('d02_transfer_failed', 'Transfer failed. Please try again.'));
    } finally {
      sendingToLearningRef.current = false;
      setSendingToLearning(false);
    }
  };

  // ── Reorder (drag sederhana via tombol ↑↓ dalam folder yang sama) ──
  const moveNoteInList = (id: string, dir: -1 | 1) => {
    if (searchText.trim() || currentFolderId <= 0) return; // reorder hanya di folder konkret tanpa search (parity constraint tampilan)
    const list = visibleNotes.map((n) => String(n.id));
    const i = list.indexOf(String(id));
    const j = i + dir;
    if (i < 0 || j < 0 || j >= list.length) return;
    const next = [...list]; [next[i], next[j]] = [next[j], next[i]];
    reorderNotes(next);
  };

  // ── Render folder tree recursive ──
  const renderFolder = (node: FolderNode, depth: number) => {
    // L01: saat search folder aktif, semua hasil dipaksa terbuka.
    const isOpen = folderQuery ? true : expanded[node.id] !== false;
    const selected = String(currentFolderId) === node.id;
    const hasKids = node.children.length > 0;
    return (
      <div key={node.id}>
        <div
          className={`group flex items-center gap-1.5 py-2 pr-1 rounded-lg cursor-pointer text-[13px] ${selected ? 'bg-cyan-950/60 text-cyan-300 border border-cyan-500/40' : 'text-slate-300 hover:bg-slate-800/70 border border-transparent'}`}
          style={{ paddingLeft: `${8 + depth * 16}px` }}
          onClick={() => { setCurrentFolderId(parseInt(node.id) || -1); setCurrentNoteId(null); }}
        >
          <button
            className="w-5 shrink-0 text-slate-500 hover:text-slate-200"
            onClick={(e) => { e.stopPropagation(); setExpanded((x) => ({ ...x, [node.id]: !isOpen })); }}
            tabIndex={-1}
          >
            {hasKids ? (isOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />) : ' '}
          </button>
          <span className="shrink-0">{node.icon}</span>
          <span className="truncate flex-1 font-semibold">{node.name}</span>
          {/* Aksi konteks folder (parity menu) */}
          <div className="hidden group-hover:flex items-center gap-0.5 shrink-0" onClick={(e) => e.stopPropagation()}>
            <button title={t('notes_add_subfolder', 'Tambah subfolder')} onClick={() => setNewFolderName(node.id)} className="ct-act text-cyan-300"><FolderPlus className="w-3 h-3" /></button>
            <button title={t('notes_edit_folder', 'Ubah nama folder')} onClick={() => setRenameFor({ id: node.id, name: node.name })} className="ct-act text-cyan-300"><Pencil className="w-3 h-3" /></button>
            <button title={t('notes_edit_icon', 'Ubah ikon')} onClick={() => setIconPickerFor(node.id)} className="ct-act text-cyan-300"><Smile className="w-3 h-3" /></button>
            <button title={t('notes_duplicate_folder', 'Duplikat folder')} onClick={() => duplicateNoteFolder(node.id)} className="ct-act text-cyan-300"><Copy className="w-3 h-3" /></button>
            <button title={t('notes_delete', 'Hapus')} onClick={() => confirmDeleteFolder(node)} className="p-1 text-slate-500 hover:text-rose-400"><Trash2 className="w-3 h-3" /></button>
          </div>
        </div>
        {isOpen && node.children.map((c) => renderFolder(c, depth + 1))}
      </div>
    );
  };

  const folderChildCount = (folderId: string | null): number => {
    let count = notes.filter((n) => String(n.folderId) === String(folderId)).length;
    for (const f of noteFolders.filter((x) => String(x.parentId) === String(folderId))) count += folderChildCount(String(f.id));
    return count;
  };

  return (
    <div className="space-y-5" onClick={closeDropdowns}>
      {/* I05 (v1.7.2): Signature Notes — 'wave' (garis tulisan) + aksen slate */}
      <PageSignature
        icon={<FileText className="w-6 h-6" />}
        title={t('notes_title', 'Catatan')}
        tagline={t('nav_notes', 'Notes')}
        accent="#94a3b8"
        pattern="wave"
        right={
          <div className="flex items-center gap-2">
            <button
              onClick={handleArchiveToggle}
              disabled={!activeNote}
              className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-bold text-slate-200 disabled:opacity-40"
            >
              <Archive className="w-3.5 h-3.5" />
              {activeNote?.isArchived ? t('notes_unarchive', 'Kembalikan') : t('notes_archive', 'Arsipkan')}
            </button>
            <button
              onClick={() => setShowArchived((s) => !s)}
              className={`flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-bold border ${showArchived ? 'bg-cyan-950/60 border-cyan-500/50 text-cyan-300' : 'bg-slate-800 border-slate-700 text-slate-200 hover:bg-slate-700'}`}
            >
              <ArchiveRestore className="w-3.5 h-3.5" />
              {showArchived ? t('notes_hide_archived', 'Sembunyikan arsip') : t('notes_show_archived', 'Tampilkan Arsip')}
            </button>
          </div>
        }
      />

      {/* ── Search (parity search bar textChanged) ── */}
      <div className="relative">
        <Search className="w-4 h-4 absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-500" />
        <input
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
          placeholder={t('notes_search_placeholder', 'Cari catatan...')}
          className="ct-input w-full rounded-2xl pl-10 pr-4 py-2.5 text-sm text-slate-100"
        />
      </div>

      {/* ── Toolbar (parity buttons row) ── */}
      <div className="flex items-center gap-2 flex-wrap">
        <button onClick={handleAddFolder} className="ct-btn ct-btn-secondary ct-btn-sm flex items-center gap-1.5">
          <FolderPlus className="w-3.5 h-3.5" /> {t('notes_add_folder', '+ Folder')}
        </button>
        <button onClick={handleAddNote} className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-cyan-500 hover:bg-cyan-400 text-slate-950 text-xs font-black">
          <Plus className="w-3.5 h-3.5" /> {t('notes_add_note', '+ Catatan')}
        </button>
        <button
          onClick={handleDuplicateNote} disabled={!activeNote} title={t('notes_duplicate_tooltip', 'Duplikat catatan aktif')}
          className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-bold text-slate-200 disabled:opacity-40">
          <Copy className="w-3.5 h-3.5" /> {t('notes_duplicate_btn', 'Duplikat')}
        </button>
        <button
          onClick={() => fileInputRef.current?.click()} disabled={!activeNote || uploading} title={t('notes_attach_file', '📎 Lampirkan File')}
          className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-bold text-slate-200 disabled:opacity-40">
          <Paperclip className="w-3.5 h-3.5" /> {t('notes_attach_file', '📎 Lampirkan File')}
        </button>
        <input
          ref={fileInputRef} type="file" multiple className="hidden"
          accept=".png,.jpg,.jpeg,.webp,.gif,.pdf,.txt,.md,.csv"
          onChange={(e) => { if (e.target.files?.length) uploadFiles(e.target.files); e.target.value = ''; }}
        />
        <button
          onClick={() => (activeNote ? setLearnPicker(true) : showToast('damage', t('msg_error', 'Error'), t('notes_to_learning_no_note', 'Pilih catatan dulu.')))}
          title={t('notes_to_learning_title', 'Kirim ke Learning sebagai source')}
          className="ct-btn ct-btn-secondary ct-btn-sm flex items-center gap-1.5">
          <Send className="w-3.5 h-3.5" /> {t('notes_to_learning', '→ Learning')}
        </button>
        <button onClick={handleDelete} disabled={!activeNote} className="ct-btn ct-btn-danger ct-btn-sm flex items-center gap-1.5 disabled:opacity-40">
          <Trash2 className="w-3.5 h-3.5" /> {t('notes_delete', 'Hapus')}
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* ── LEFT: folder tree + notes list (parity splitter left) ── */}
        <div className="lg:col-span-4 xl:col-span-3 space-y-3">
          <div className="ct-panel p-3">
            <div className="flex items-center justify-between mb-1.5 px-1">
              <span className="text-[11px] font-bold text-slate-400">{t('notes_folder_label', 'Folder')}</span>
              <div className="flex gap-1">
                <button onClick={() => setExpanded(Object.fromEntries(allFolderIds.map((id) => [id, true])))} className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 hover:text-slate-200">{t('expand_all', 'Expand')}</button>
                <button onClick={() => setExpanded(Object.fromEntries(allFolderIds.map((id) => [id, false])))} className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 hover:text-slate-200">{t('collapse_all', 'Collapse')}</button>
              </div>
            </div>
            {/* L01: search folder baru */}
            <div className="relative mb-1.5 px-1">
              <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
              <input
                value={folderSearch}
                onChange={(e) => setFolderSearch(e.target.value)}
                placeholder={t('notes_folder_search', 'Cari folder…')}
                className="ct-input w-full rounded-lg pl-8 pr-2 py-1.5 text-xs text-slate-100"
              />
            </div>
            <div className="max-h-72 overflow-y-auto pr-1">
              {/* "Semua Catatan" (-1) & "Tanpa Folder" (0) parity item khusus */}
              <button
                onClick={() => { setCurrentFolderId(-1); setCurrentNoteId(null); }}
                className={`w-full flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-semibold ${currentFolderId === -1 ? 'bg-cyan-950/60 text-cyan-300 border border-cyan-500/40' : 'text-slate-300 hover:bg-slate-800/70 border border-transparent'}`}>
                📋 <span className="truncate">{t('notes_all', 'Semua Catatan')}</span>
                <span className="ml-auto text-[10px] text-slate-500">{notes.filter((n) => showArchived || !n.isArchived).length}</span>
              </button>
              <button
                onClick={() => { setCurrentFolderId(0); setCurrentNoteId(null); }}
                className={`w-full flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-semibold ${currentFolderId === 0 ? 'bg-cyan-950/60 text-cyan-300 border border-cyan-500/40' : 'text-slate-300 hover:bg-slate-800/70 border border-transparent'}`}>
                📄 <span className="truncate">{t('notes_no_folder', 'Tanpa Folder')}</span>
                <span className="ml-auto text-[10px] text-slate-500">{notes.filter((n) => !n.folderId && (showArchived || !n.isArchived)).length}</span>
              </button>
              {folderTree.map((n) => renderFolder(n, 0))}
              {folderQuery && folderTree.length === 0 && (
                <p className="text-[11px] text-slate-500 px-2 py-2">{t('notes_folder_search_empty', 'Tidak ada folder yang cocok.')}</p>
              )}
            </div>
          </div>

          {/* Notes list (parity notes_list) */}
          <div className="ct-panel p-2 space-y-1.5 max-h-[430px] overflow-y-auto">
            {visibleNotes.length === 0 && (
              <p className="text-[11px] text-slate-500 text-center py-6">{t('notes_empty', 'Tidak ada catatan.')}</p>
            )}
            {visibleNotes.map((n, idx) => (
              <div
                key={n.id}
                onClick={() => setCurrentNoteId(String(n.id))}
                className={`group ct-task-card ct-row-press p-2.5 rounded-xl cursor-pointer ${String(currentNoteId) === String(n.id) ? 'bg-cyan-950/50 border-cyan-500/40' : ''}`}
              >
                <div className="flex items-center gap-1.5">
                  <span className={`font-bold text-xs truncate flex-1 ${String(currentNoteId) === String(n.id) ? 'text-cyan-300' : 'text-slate-200'}`}>
                    {n.title || 'Untitled'}
                  </span>
                  {n.isArchived && <Archive className="w-3 h-3 text-slate-500 shrink-0" />}
                  {/* G02: sematkan catatan */}
                  <button
                    onClick={(e) => { e.stopPropagation(); updateNote(n.id, n.title || 'Untitled', n.content || '', n.folderId ?? null, !n.isPinned); }}
                    title={n.isPinned ? t('note_unpin', 'Lepas sematan') : t('note_pin', 'Sematkan')}
                    aria-label={n.isPinned ? t('note_unpin', 'Lepas sematan') : t('note_pin', 'Sematkan')}
                    aria-pressed={!!n.isPinned}
                    className="shrink-0 p-0.5 rounded hover:bg-slate-700/60"
                  >
                    <Pin className={`w-3 h-3 ${n.isPinned ? 'text-amber-400 fill-amber-400' : 'text-slate-600'}`} />
                  </button>
                  {/* Reorder via ↑↓ (drag-drop browser→ tombol parity konversi) */}
                  {currentFolderId > 0 && !searchText.trim() && (
                    <span className="hidden group-hover:inline-flex gap-0.5" onClick={(e) => e.stopPropagation()}>
                      <button disabled={idx === 0} onClick={() => moveNoteInList(String(n.id), -1)} className="text-[10px] px-1 text-slate-500 hover:text-cyan-300 disabled:opacity-30">↑</button>
                      <button disabled={idx === visibleNotes.length - 1} onClick={() => moveNoteInList(String(n.id), 1)} className="text-[10px] px-1 text-slate-500 hover:text-cyan-300 disabled:opacity-30">↓</button>
                    </span>
                  )}
                </div>
                <p className="text-[10px] text-slate-500 truncate mt-0.5">
                  {(n.content || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 60)}
                </p>
                <p className="text-[9px] text-slate-600 mt-0.5">{(n.updatedAt || '').replace('T', ' ').slice(0, 16)}</p>
              </div>
            ))}
          </div>
        </div>

        {/* ── RIGHT: editor (parity notes editor pane) ── */}
        <div className="lg:col-span-8 xl:col-span-9">
          {!activeNote ? (
            <div className="ct-panel p-14 text-center text-slate-500">
              <p className="text-base font-semibold">{t('notes_select_hint', 'Pilih atau buat catatan untuk mulai menulis.')}</p>
            </div>
          ) : (
            <div className="ct-panel p-4 space-y-3" onClick={(e) => e.stopPropagation()}>
              {/* Format toolbar */}
              <div className="flex items-center gap-1.5 flex-wrap border-b border-slate-800 pb-2.5">
                <button onMouseDown={(e) => e.preventDefault()} onClick={() => exec('bold')} className="ct-btn ct-btn-secondary ct-btn-sm text-sm font-black text-slate-200 " title={t('notes_bold', 'Tebal')}>B</button>
                <button onMouseDown={(e) => e.preventDefault()} onClick={() => exec('italic')} className="ct-btn ct-btn-secondary ct-btn-sm text-sm italic text-slate-200 " title={t('notes_italic', 'Miring')}>I</button>
                <button onMouseDown={(e) => e.preventDefault()} onClick={() => exec('underline')} className="ct-btn ct-btn-secondary ct-btn-sm text-sm underline text-slate-200 " title={t('notes_underline', 'Garis bawah')}>U</button>
                <button onMouseDown={(e) => e.preventDefault()} onClick={() => exec('strikeThrough')} className="ct-btn ct-btn-secondary ct-btn-sm text-sm line-through text-slate-200 " title={t('notes_strike', 'Coret')}>S</button>
                <select
                  value={fontSize}
                  onChange={(e) => { const v = Number(e.target.value); setFontSize(v); exec('fontSize', String(Math.min(7, Math.max(1, Math.round(v / 4) + 1)))); }}
                  className="bg-slate-800 border border-slate-700 rounded-lg text-xs text-slate-200 px-1.5 py-1.5"
                  title={t('learning_font_size', 'Ukuran Font')}
                >
                  {FONT_SIZES.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
                <label className="flex items-center gap-1 ct-btn ct-btn-secondary ct-btn-sm px-1.5 py-1 rounded-lg text-xs text-slate-300 cursor-pointer" title={t('notes_color', 'Warna teks')}>
                  <Type className="w-3.5 h-3.5" />
                  <input type="color" value={fontColor} onChange={(e) => { setFontColor(e.target.value); exec('foreColor', e.target.value); }} className="w-5 h-5 bg-transparent border-0 cursor-pointer" />
                </label>
                <label className="flex items-center ct-btn ct-btn-secondary ct-btn-sm px-1.5 py-1 rounded-lg text-xs text-slate-300 cursor-pointer" title={t('notes_highlight', 'Highlight')}>
                  🖍
                  <input type="color" defaultValue="#facc15" onChange={(e) => exec('hiliteColor', e.target.value)} className="w-5 h-5 bg-transparent border-0 cursor-pointer" />
                </label>
                <button onMouseDown={(e) => e.preventDefault()} onClick={() => {
                  const sel = selectionText();
                  if (sel) insertHtmlAtCaret(`<sup>${sel}</sup>`); else insertTextFallback('x²');
                }} className="ct-btn ct-btn-secondary ct-btn-sm text-xs text-slate-200 " title={t('notes_superscript', 'Superskrip')}>x²</button>
                <button onMouseDown={(e) => e.preventDefault()} onClick={() => {
                  const sel = selectionText();
                  if (sel) insertHtmlAtCaret(`<sub>${sel}</sub>`); else insertTextFallback('x₁');
                }} className="ct-btn ct-btn-secondary ct-btn-sm text-xs text-slate-200 " title={t('notes_subscript', 'Subskrip')}>x₁</button>
                <button onMouseDown={(e) => e.preventDefault()} onClick={insertFraction} className="ct-btn ct-btn-secondary ct-btn-sm text-xs text-slate-200 " title={t('notes_fraction', 'Pecahan')}>⅟</button>

                {/* Menu simbol Σ */}
                <div className="relative" onClick={(e) => e.stopPropagation()}>
                  <button onMouseDown={(e) => e.preventDefault()} onClick={() => { setShowSymbols((s) => !s); setShowLatexMenu(false); }}
                    className="ct-btn ct-btn-secondary ct-btn-sm text-sm text-slate-200 " title={t('notes_symbols', 'Simbol')}>Σ</button>
                  {showSymbols && (
                    <div className="absolute top-full mt-1 left-0 z-30 w-80 bg-slate-900 border border-slate-700 rounded-xl p-2 shadow-2xl">
                      {/* P55: palette kategori — Yunani/Operator/Panah/Relasi/Kalkulus/Huruf/Template */}
                      <div className="flex flex-wrap gap-1 mb-2">
                        <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => setSymbolTab('sym')}
                          className={`px-2 py-0.5 rounded-md text-[10px] font-bold border ${symbolTab === 'sym' ? 'bg-cyan-500/20 border-cyan-500/50 text-cyan-300' : 'bg-slate-800 border-slate-700 text-slate-300 hover:bg-slate-700'}`}>
                          {t('notes_symbols', 'Simbol')}
                        </button>
                        {MATH_PALETTE.map((c) => (
                          <button key={c.id} type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => setSymbolTab(c.id)}
                            className={`px-2 py-0.5 rounded-md text-[10px] font-bold border ${symbolTab === c.id ? 'bg-cyan-500/20 border-cyan-500/50 text-cyan-300' : 'bg-slate-800 border-slate-700 text-slate-300 hover:bg-slate-700'}`}>
                            {t(c.i18nKey, lang === 'id' ? c.fallbackId : c.fallbackEn)}
                          </button>
                        ))}
                      </div>
                      <div className="grid grid-cols-8 gap-1 max-h-56 overflow-y-auto">
                        {symbolTab === 'sym'
                          ? SYMBOLS.map((s, i) => (
                              <button key={`${s}_${i}`} onMouseDown={(e) => e.preventDefault()} onClick={() => { insertTextFallback(s); setShowSymbols(false); }}
                                className="text-base py-1 rounded-lg hover:bg-slate-700 text-slate-200">{s}</button>
                            ))
                          : (MATH_PALETTE.find((c) => c.id === symbolTab)?.items || []).map((it, i) => (
                              <button key={`${symbolTab}_${i}`} onMouseDown={(e) => e.preventDefault()} title={it.title || it.insert}
                                onClick={() => { insertTextFallback(it.insert); setShowSymbols(false); }}
                                className="text-sm py-1 px-1 rounded-lg hover:bg-slate-700 text-slate-200 truncate">{it.label}</button>
                            ))}
                      </div>
                    </div>
                  )}
                </div>

                {/* Menu ∑ LaTeX (parity _latex_menu) */}
                <div className="relative" onClick={(e) => e.stopPropagation()}>
                  <button onMouseDown={(e) => e.preventDefault()} onClick={() => { setShowLatexMenu((s) => !s); setShowSymbols(false); }}
                    className="px-2.5 py-1.5 rounded-lg bg-indigo-900/60 border border-indigo-500/40 text-sm text-indigo-200 hover:bg-indigo-800/60" title={t('notes_latex', 'LaTeX')}>∑</button>
                  {showLatexMenu && (
                    <div className="absolute top-full mt-1 left-0 z-30 w-56 bg-slate-900 border border-slate-700 rounded-xl p-1 shadow-2xl text-xs">
                      <button onClick={() => { latexConvertSelection(); setShowLatexMenu(false); }} className="w-full text-left px-3 py-2 rounded-lg hover:bg-slate-800 text-slate-200">{t('notes_math_convert_sel', 'Konversi seleksi LaTeX → Unicode')}</button>
                      <button onClick={() => { latexConvertAll(); setShowLatexMenu(false); }} className="w-full text-left px-3 py-2 rounded-lg hover:bg-slate-800 text-slate-200">{t('notes_math_convert_all', 'Konversi semua LaTeX → Unicode')}</button>
                      <div className="border-t border-slate-800 my-1" />
                      <button onClick={() => { latexPreview(); setShowLatexMenu(false); }} className="w-full text-left px-3 py-2 rounded-lg hover:bg-slate-800 text-slate-200">{t('notes_math_preview', 'Pratinjau LaTeX')}</button>
                    </div>
                  )}
                </div>

                {/* Zoom (display-only, parity zoom slider) */}
                <div className="ml-auto flex items-center gap-1.5">
                  <span className="text-[10px] text-slate-500">{zoom}%</span>
                  <input
                    type="range" min={50} max={200} step={10} value={zoom}
                    onChange={(e) => setZoom(Number(e.target.value))}
                    className="w-24 accent-cyan-500"
                  />
                  <button
                    onClick={handleSave}
                    disabled={saving}
                    className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-slate-950 text-xs font-black disabled:opacity-50"
                  >
                    <Save className="w-3.5 h-3.5" /> {t('notes_save', 'Simpan')}{dirty ? '*' : ''}
                  </button>
                </div>
              </div>

              {/* Title (parity title_edit) */}
              <input
                value={editTitle}
                onChange={(e) => { setEditTitle(e.target.value); setDirty(true); }}
                placeholder={t('notes_title_label', 'Judul')}
                className="w-full bg-transparent text-lg font-black text-slate-100 focus:outline-none border-b border-slate-800 pb-2"
              />

              {/* Content (parity content_edit rich text + zoom CSS) */}
              <div
                ref={contentRef}
                contentEditable
                suppressContentEditableWarning
                onInput={() => setDirty(true)}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => { e.preventDefault(); if (e.dataTransfer?.files?.length) uploadFiles(e.dataTransfer.files); }}
                onPaste={(e) => {
                  // P54: clipboard berisi FILE/gambar → upload sebagai lampiran;
                  // teks biasa tetap tempel teks (perilaku default).
                  const files = e.clipboardData?.files;
                  if (files && files.length) { e.preventDefault(); uploadFiles(files); }
                }}
                className="min-h-[340px] max-h-[60vh] overflow-y-auto bg-slate-950/60 border border-slate-800 rounded-xl p-4 text-slate-100 focus:outline-none focus:border-cyan-500"
                style={{ fontSize: `${(fontSize * zoom) / 100}px`, zoom: zoom / 100 }}
              />
              <NoteAttachments
                attachments={noteAttachments.filter((a) => String(a.noteId) === String(activeNote.id))}
                onDelete={deleteAttachment}
              />
              <p className="text-[10px] text-slate-600">
                {t('notes_attach_paste_hint', 'Tempel file/gambar langsung ke editor, atau seret ke sini.')}
              </p>
              <p className="text-[10px] text-slate-600">
                {activeNote.updatedAt ? `${t('notes_updated', 'Diubah')}: ${String(activeNote.updatedAt).replace('T', ' ').slice(0, 16)}` : ''}
                {dirty ? ` · ${t('notes_unsaved', 'Belum disimpan')}` : ''}
              </p>
            </div>
          )}
        </div>
      </div>

      {/* ── Modal: pratinjau chunk LaTeX (parity MathPreviewDialog) ── */}
      {mathChunks && (
        <div className="ct-backdrop fixed inset-0 z-50 flex items-center justify-center p-4" onClick={() => setMathChunks(null)}>
          <div className="ct-dialog p-6 max-w-lg w-full max-h-[80vh] flex flex-col" onClick={(e) => e.stopPropagation()}>
            <h3 className="font-bold text-lg text-slate-100 mb-3">{t('notes_math_preview_title', 'Pratinjau Matematika')}</h3>
            <div className="overflow-y-auto space-y-2 flex-1 pr-1">
              {mathChunks.map((c, i) => (
                <div key={i} className="ct-body-tile p-3">
                  <p className="text-[10px] text-slate-500 font-mono break-all">{c.raw}</p>
                  <p className="text-base text-cyan-300 font-semibold mt-1">{c.converted}</p>
                </div>
              ))}
            </div>
            <button onClick={() => setMathChunks(null)} className="mt-4 w-full py-2.5 rounded-xl bg-cyan-600 text-white font-bold text-sm">{t('btn_close', 'Tutup')}</button>
          </div>
        </div>
      )}

      {/* ── Modal: ikon folder (parity IconSelectorDialog) ── */}
      {iconPickerFor && (
        <div className="fixed inset-0 bg-slate-950/80 z-50 flex items-center justify-center p-4" onClick={() => setIconPickerFor(null)}>
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 max-w-xs w-full" onClick={(e) => e.stopPropagation()}>
            <p className="text-sm font-bold text-slate-200 mb-3">{t('notes_select_icon', 'Klik icon yang diinginkan:')}</p>
            <div className="grid grid-cols-4 gap-2">
              {FOLDER_ICONS.map((ic) => (
                <button key={ic} onClick={() => { updateNoteFolder(iconPickerFor, { icon: ic }); setIconPickerFor(null); }}
                  className="text-2xl p-2.5 rounded-xl bg-slate-950 border border-slate-800 hover:border-cyan-500">{ic}</button>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* ── Modal: rename folder (parity _edit_folder_name) ── */}
      {renameFor && (
        <div className="fixed inset-0 bg-slate-950/80 z-50 flex items-center justify-center p-4" onClick={() => setRenameFor(null)}>
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 max-w-sm w-full space-y-3" onClick={(e) => e.stopPropagation()}>
            <p className="text-sm font-bold text-slate-200">{t('notes_edit_folder', 'Ubah nama folder')}</p>
            <input autoFocus defaultValue={renameFor.name}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  const v = (e.target as HTMLInputElement).value.trim();
                  if (v) updateNoteFolder(renameFor.id, { name: v });
                  setRenameFor(null);
                } else if (e.key === 'Escape') setRenameFor(null);
              }}
              className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100" />
          </div>
        </div>
      )}

      {/* ── Modal: pecahan (parity _insert_fraction dialog) ── */}
      {fractionFor && (
        <div className="fixed inset-0 bg-slate-950/80 z-50 flex items-center justify-center p-4" onClick={() => setFractionFor(null)}>
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 max-w-xs w-full space-y-3" onClick={(e) => e.stopPropagation()}>
            <p className="text-sm font-bold text-slate-200">{t('notes_fraction_title', 'Sisipkan Pecahan')}</p>
            <input autoFocus placeholder={t('notes_numerator', 'Pembilang')} value={fractionFor.num}
              onChange={(e) => setFractionFor({ ...fractionFor, num: e.target.value })}
              className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100" />
            <input placeholder={t('notes_denominator', 'Penyebut')} value={fractionFor.den}
              onChange={(e) => setFractionFor({ ...fractionFor, den: e.target.value })}
              className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100" />
            <div className="flex justify-end gap-2">
              <button onClick={() => setFractionFor(null)} className="px-4 py-2 text-sm text-slate-400">{t('msg_cancel', 'Batal')}</button>
              <button
                onClick={() => {
                  if (!fractionFor.num.trim() || !fractionFor.den.trim()) return;
                  insertHtmlAtCaret(`<span style="font-size:${fontSize}px;color:${fontColor};"><sup>${fractionFor.num.trim()}</sup>/<sub>${fractionFor.den.trim()}</sub></span> `);
                  setFractionFor(null);
                }}
                className="px-4 py-2 rounded-xl bg-cyan-600 text-white text-sm font-bold"
              >
                {t('msg_ok', 'OK')}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── Modal: kirim ke Learning (parity dialog pilih notebook) ── */}
      {learnPicker && (
        <div className="fixed inset-0 bg-slate-950/80 z-50 flex items-center justify-center p-4" onClick={() => { if (!sendingToLearning) setLearnPicker(false); }}>
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 max-w-sm w-full space-y-3" onClick={(e) => e.stopPropagation()}>
            <p className="text-sm font-bold text-slate-200 flex items-center justify-between">
              {t('notes_to_learning_title', 'Kirim ke Learning sebagai source')}
              <button disabled={sendingToLearning} aria-label={t('dialog_cancel', 'Cancel')} onClick={() => setLearnPicker(false)} className="text-slate-500 hover:text-slate-300"><X className="w-4 h-4" /></button>
            </p>
            <div className="space-y-1.5 max-h-64 overflow-y-auto">
              {notebooks.map((nb) => (
                <button key={nb.id} disabled={sendingToLearning} onClick={() => void handleSendToLearning(nb.id)}
                  className="w-full text-left px-3 py-2.5 rounded-xl bg-slate-950 border border-slate-800 hover:border-violet-500 text-sm text-slate-200">
                  {nb.icon || '📚'} {nb.title}
                </button>
              ))}
              {notebooks.length === 0 && <p className="text-xs text-slate-500">{t('learning_no_notebook', 'Buat notebook dulu!')}</p>}
            </div>
          </div>
        </div>
      )}

      {/* ── Modal: new folder/subfolder (parity QInputDialog) ── */}
      {newFolderName !== null && (
        <div className="fixed inset-0 bg-slate-950/80 z-[55] flex items-center justify-center p-4" onClick={() => setNewFolderName(null)}>
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 max-w-sm w-full space-y-3" onClick={(e) => e.stopPropagation()}>
            <p className="text-sm font-bold text-slate-200">
              {newFolderName === '' ? t('notes_folder_name', 'Nama folder') : t('notes_subfolder_title', 'Subfolder baru')}
            </p>
            <input
              autoFocus
              placeholder={newFolderName === '' ? t('notes_folder_name_ph', 'Nama folder baru') : t('notes_subfolder_name', 'Nama subfolder')}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  const v = (e.target as HTMLInputElement).value.trim();
                  if (v) addNoteFolder(v, DEFAULT_EMOJI, newFolderName === '' ? null : String(newFolderName));
                  setNewFolderName(null);
                } else if (e.key === 'Escape') setNewFolderName(null);
              }}
              className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100"
            />
          </div>
        </div>
      )}
    </div>
  );
};
