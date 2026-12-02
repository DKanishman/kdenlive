/* SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL */
#include "mcpprojectextras.h"
#include "bin/projectclip.h"
#include "bin/projectfolder.h"
#include "bin/projectitemmodel.h"
#include "core.h"
#include "doc/docundostack.hpp"
#include "doc/kdenlivedoc.h"
#include "mcphelpers.h"
#include "project/dialogs/noteswidget.h"
#include "project/notesplugin.h"
#include "project/projectmanager.h"
#include "timeline2/model/timelineitemmodel.hpp"
#include <QApplication>
#include <QCryptographicHash>
#include <QFont>
#include <QPointer>
#include <QRegularExpression>
#include <QSet>
#include <QTextBlock>
#include <QTextCursor>
#include <QTextDocument>
#include <QTextFragment>
#include <QThread>
#include <QUndoCommand>
#include <QUuid>
#include <algorithm>
namespace {
QString k(const char *value)
{
    return QString::fromLatin1(value);
}
QJsonObject str(const char *description)
{
    return Mcp::property(k("string"), k(description));
}
QJsonObject num(const char *description)
{
    return Mcp::property(k("integer"), k(description));
}
QJsonObject flag(const char *description)
{
    return Mcp::property(k("boolean"), k(description));
}
QJsonObject list(const char *description)
{
    auto value = Mcp::property(k("array"), k(description));
    value.insert(k("items"), QJsonObject{});
    return value;
}
bool text(const QJsonValue &value, QString &result, int maximum = 4096, bool empty = false)
{
    if (!value.isString()) return false;
    result = value.toString();
    if ((!empty && result.isEmpty()) || result.size() > maximum || result.contains(QChar::Null)) return false;
    for (qsizetype index = 0; index < result.size(); ++index) {
        if (result.at(index).isHighSurrogate()) {
            if (++index >= result.size() || !result.at(index).isLowSurrogate()) return false;
        } else if (result.at(index).isLowSurrogate()) {
            return false;
        }
    }
    return true;
}
QString hash(const QByteArray &bytes)
{
    return QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
}
QString hash(const QJsonObject &value)
{
    return hash(QJsonDocument(value).toJson(QJsonDocument::Compact));
}
constexpr int MetadataChangeLimit = 64;
constexpr int MetadataKeyLimit = 256;
constexpr int MetadataValueLimit = 4096;
constexpr int MetadataBatchBytes = 64 * 1024;

bool writableMetadataKey(const QString &key)
{
    // Project Settings uses this prefix and suffix. Export also consumes these
    // keys as XML attribute names, so do not create keys containing whitespace
    // or delimiters. Previously loaded legacy keys stay in the native map.
    static const QRegularExpression pattern(QStringLiteral("\\Ameta\\.attr\\.[\\p{L}\\p{N}_][\\p{L}\\p{M}\\p{N}_.-]*\\.markup\\z"));
    return pattern.match(key).hasMatch();
}
bool metadataValue(const QJsonValue &json, QString &value)
{
    if (!text(json, value, MetadataValueLimit) || value.trimmed().isEmpty()) return false;
    return std::none_of(value.cbegin(), value.cend(), [](QChar character) {
        const auto unit = character.unicode();
        // Carriage returns normalize during native XML loading. A typed set
        // promises to preserve the supplied value through that load.
        return (unit < 0x20 && unit != '\t' && unit != '\n') || unit == 0xfffe || unit == 0xffff;
    });
}
QJsonObject metadataReadback(const QMap<QString, QString> &metadata)
{
    QJsonObject values;
    QJsonArray keys;
    for (auto field = metadata.cbegin(); field != metadata.cend(); ++field) {
        values.insert(field.key(), field.value());
        keys.append(field.key());
    }
    return {{k("metadata"), values}, {k("keys"), keys}};
}
class EditMetadataCommand final : public QUndoCommand
{
public:
    EditMetadataCommand(KdenliveDoc *document, const QMap<QString, QString> &before, const QMap<QString, QString> &after, const QStringList &keys)
        : QUndoCommand(k("MCP edit project metadata"))
        , m_document(document)
        , m_before(before)
        , m_after(after)
        , m_keys(keys)
    {
    }

    void redo() override { apply(m_before, m_after); }
    void undo() override { apply(m_after, m_before); }

private:
    void apply(const QMap<QString, QString> &expected, const QMap<QString, QString> &replacement)
    {
        if (!m_document || m_document->closing || !pCore || pCore->currentDoc() != m_document.data()) {
            setObsolete(true);
            return;
        }
        auto current = m_document->metadata();
        if (current != expected) {
            // Project Settings can edit metadata outside the undo stack. Keep
            // those edits dirty and preserve them even when undo reaches what
            // was previously a clean index.
            m_document->commandStack()->resetClean();
            for (const auto &key : m_keys) {
                if (current.contains(key) != expected.contains(key) || current.value(key) != expected.value(key)) {
                    setObsolete(true);
                    return;
                }
            }
        }
        for (const auto &key : m_keys) {
            if (replacement.contains(key))
                current.insert(key, replacement.value(key));
            else
                current.remove(key);
        }
        m_document->setMetadata(current);
    }

    QPointer<KdenliveDoc> m_document;
    QMap<QString, QString> m_before;
    QMap<QString, QString> m_after;
    QStringList m_keys;
};

NotesWidget *notesWidget()
{
    const auto manager = pCore->projectManager();
    const auto plugin = manager ? manager->findChild<NotesPlugin *>() : nullptr;
    return plugin ? plugin->widget() : nullptr;
}
// Plain-text inspection of saved notes must not load linked local images.
class SavedNotesDocument : public QTextDocument
{
protected:
    QVariant loadResource(int, const QUrl &) override { return {}; }
};
bool boundary(const QString &value, int offset)
{
    return offset >= 0 && offset <= value.size() &&
           !(offset > 0 && offset < value.size() && value.at(offset - 1).isHighSurrogate() && value.at(offset).isLowSurrogate());
}
QJsonObject notesReadback(NotesWidget *widget, const QString &savedHtml = {})
{
    QString html, plain;
    SavedNotesDocument savedDocument;
    QTextDocument *document = widget ? widget->document() : &savedDocument;
    if (widget) {
        html = widget->toHtml();
        plain = widget->toPlainText();
    } else {
        html = savedHtml;
        document->setHtml(html);
        plain = document->toPlainText();
    }
    const auto context = QJsonObject{{k("documentId"), pCore->currentDoc()->uuid().toString()}, {k("html"), html}};
    QJsonArray anchors;
    for (auto block = document->begin(); block.isValid(); block = block.next())
        for (auto entry = block.begin(); !entry.atEnd(); ++entry) {
            const auto fragment = entry.fragment();
            const auto format = fragment.charFormat();
            if (fragment.isValid() && format.isAnchor())
                anchors.append(QJsonObject{
                    {k("start"), fragment.position()}, {k("length"), fragment.length()}, {k("href"), format.anchorHref()}, {k("text"), fragment.text()}});
        }
    return {{k("text"), plain},
            {k("html"), html},
            {k("anchors"), anchors},
            {k("notesToken"), hash(context)},
            {k("guiAvailable"), bool(widget)},
            {k("historyScope"), k("notes")},
            {k("timelineHistoryChanged"), false},
            {k("canUndo"), widget && widget->document()->isUndoAvailable()},
            {k("canRedo"), widget && widget->document()->isRedoAvailable()}};
}
struct Cleanup
{
    QJsonArray eligible;
    QHash<QString, std::shared_ptr<ProjectClip>> sources;
    QString token;
};
Cleanup cleanupState()
{
    Cleanup result;
    auto clips = pCore->projectItemModel()->getRootFolder()->childClips();
    std::sort(clips.begin(), clips.end(), [](const auto &a, const auto &b) { return a->clipId() < b->clipId(); });
    for (const auto &clip : clips) {
        if (!clip || clip->clipType() == ClipType::Timeline || clip->isIncludedInTimeline()) continue;
        const bool ready = clip->statusReady() || clip->clipStatus() == FileStatus::StatusMissing;
        const QJsonObject item{{k("binId"), clip->clipId()},
                               {k("name"), clip->clipName()},
                               {k("resource"), clip->getOriginalUrl()},
                               {k("readyForCleanup"), ready},
                               {k("sourceFilesPreserved"), true}};
        result.eligible.append(item);
        result.sources.insert(clip->clipId(), clip);
    }
    result.token = hash(QJsonObject{{k("documentId"), pCore->currentDoc()->uuid().toString()}, {k("sources"), result.eligible}});
    return result;
}
} // namespace

namespace McpProjectExtras {
QJsonArray toolCatalog()
{
    const auto expected = str("Fresh whole-project expectedState.");
    const QJsonObject metadataChange{{k("type"), k("object")},
                                     {k("properties"),
                                      QJsonObject{{k("key"), str("Exact native key, for example meta.attr.title.markup.")},
                                                  {k("operation"), QJsonObject{{k("type"), k("string")}, {k("enum"), QJsonArray{k("set"), k("remove")}}}},
                                                  {k("value"), str("Nonblank plain text for set. Omit for remove.")}}},
                                     {k("required"), QJsonArray{k("key"), k("operation")}},
                                     {k("additionalProperties"), false}};
    const QJsonObject metadataChanges{{k("type"), k("array")},
                                      {k("description"), k("Unique exact-key operations. All changes validate before any native edit.")},
                                      {k("minItems"), 1},
                                      {k("maxItems"), MetadataChangeLimit},
                                      {k("items"), metadataChange}};
    return {Mcp::tool(k("get_project_metadata"), k("Read the live native project metadata map and its keys in native order."), {}, {}, true),
            Mcp::tool(k("edit_project_metadata"),
                      k("Set or remove explicit native project metadata fields in one document undo command. Use native Save to persist the edit."),
                      {{k("expectedState"), expected}, {k("changes"), metadataChanges}}, {k("expectedState"), k("changes")}),
            Mcp::tool(k("get_project_notes"), k("Read native project notes, links and the separate notes history."), {}, {}, true),
            Mcp::tool(k("edit_project_notes"),
                      k("Edit the actual NotesWidget through native text history, separate from timeline undo. UTF16 ranges cannot split surrogate pairs."),
                      {{k("expectedState"), expected},
                       {k("expectedNotes"), str("Exact notesToken.")},
                       {k("operation"), str("replace, insert, remove, format, undo, redo, add_timecode.")},
                       {k("start"), num("UTF16 start offset.")},
                       {k("length"), num("UTF16 length.")},
                       {k("text"), str("Plain note text, up to 131072 UTF16 units.")},
                       {k("bold"), flag("Selected text bold.")},
                       {k("italic"), flag("Selected text italic.")},
                       {k("underline"), flag("Selected text underline.")},
                       {k("binId"), str("Timecode source bin ID; omit for sequence.")},
                       {k("sequenceId"), str("Explicit sequence UUID for timeline timecode.")},
                       {k("frame"), num("Timecode frame.")}},
                      {k("expectedState"), k("expectedNotes"), k("operation")}),
            Mcp::tool(k("inspect_unused_sources"), k("List attached unused native sources eligible for exact source-preserving cleanup."), {}, {}, true),
            Mcp::tool(k("clean_project"), k("Remove exactly the prepared unused bin IDs in one native undo command. Original source files are preserved."),
                      {{k("expectedState"), expected},
                       {k("cleanupToken"), str("Exact cleanupToken from inspect_unused_sources.")},
                       {k("binIds"), list("Explicit unique bin IDs to remove.")}},
                      {k("expectedState"), k("cleanupToken"), k("binIds")})};
}
QJsonObject callTool(QObject *owner, const QString &name, const QJsonObject &args, const QJsonObject &state, const std::function<QJsonObject()> &reader)
{
    bool known = false;
    for (const auto &tool : toolCatalog())
        if (tool.toObject().value(k("name")) == name) {
            known = true;
            break;
        }
    if (!known) return {};
    auto reject = [&](const char *code, const QString &message) { return Mcp::failure(k(code), message, reader ? reader() : state); };
    auto finish = [&](QJsonObject result) {
        result.insert(k("ok"), true);
        result.insert(k("state"), reader ? reader() : state);
        return Mcp::toolResult(result);
    };
    if (!owner || !qApp || owner->thread() != qApp->thread() || QThread::currentThread() != qApp->thread())
        return reject("GUI_THREAD_REQUIRED", k("Use the owning native GUI thread."));
    QPointer<KdenliveDoc> document = pCore ? pCore->currentDoc() : nullptr;
    if (!document || document->loading || document->closing || !pCore->projectItemModel() || !pCore->projectItemModel()->getRootFolder())
        return reject("NOT_READY", k("No native document/bin is available."));
    const bool mutation = name == k("edit_project_metadata") || name == k("edit_project_notes") || name == k("clean_project");
    if (mutation && (args.value(k("expectedState")).toString().isEmpty() || args.value(k("expectedState")) != state.value(k("expectedState"))))
        return reject("STALE_STATE", k("Read current native state before editing."));
    if (name == k("get_project_metadata")) {
        if (!args.isEmpty()) return reject("INVALID_ARGUMENT", k("Project metadata inspection takes no arguments."));
        return finish(metadataReadback(document->metadata()));
    }
    if (name == k("edit_project_metadata")) {
        const auto rows = args.value(k("changes"));
        if (args.size() != 2 || !rows.isArray() || rows.toArray().isEmpty() || rows.toArray().size() > MetadataChangeLimit)
            return reject("INVALID_ARGUMENT", k("Supply expectedState and 1-64 explicit metadata changes."));
        const auto before = document->metadata();
        auto after = before;
        QSet<QString> requestedKeys;
        QStringList changedKeys;
        qsizetype bytes = 0;
        for (const auto &row : rows.toArray()) {
            const auto item = row.toObject();
            const auto operation = item.value(k("operation")).toString();
            QString key, value;
            if (!text(item.value(k("key")), key, MetadataKeyLimit) || requestedKeys.contains(key))
                return reject("INVALID_ARGUMENT", k("Use a unique bounded native key for each metadata change."));
            requestedKeys.insert(key);
            if (operation == k("set")) {
                if (item.size() != 3 || !writableMetadataKey(key) || !metadataValue(item.value(k("value")), value))
                    return reject("INVALID_ARGUMENT", k("Set requires a native meta.attr.<field>.markup key and nonblank XML-safe metadata text."));
                if (!before.contains(key) || before.value(key) != value) {
                    after.insert(key, value);
                    changedKeys.append(key);
                }
            } else if (operation == k("remove")) {
                if (item.size() != 2 || (!writableMetadataKey(key) && !before.contains(key)))
                    return reject("INVALID_ARGUMENT", k("Remove requires an exact native metadata key without a value."));
                if (after.remove(key)) changedKeys.append(key);
            } else {
                return reject("INVALID_ARGUMENT", k("Metadata operations are set or remove."));
            }
            bytes += key.toUtf8().size() + value.toUtf8().size();
            if (bytes > MetadataBatchBytes) return reject("LIMIT", k("Metadata changes exceed 64 KiB of UTF-8 text."));
        }
        changedKeys.sort();
        if (!changedKeys.isEmpty()) {
            auto stack = document->commandStack();
            if (!stack) return reject("NOT_READY", k("No native document undo stack is available."));
            if (document->isModified() && stack->isClean()) stack->resetClean();
            stack->push(new EditMetadataCommand(document.data(), before, after, changedKeys));
            if (!document || document->metadata() != after)
                return reject("EDIT_FAILED", k("Native metadata did not match the requested changes. Inspect state before retrying."));
        }
        auto result = metadataReadback(document->metadata());
        result.insert(k("changedKeys"), QJsonArray::fromStringList(changedKeys));
        result.insert(k("changed"), !changedKeys.isEmpty());
        result.insert(k("undoable"), !changedKeys.isEmpty());
        return finish(result);
    }
    if (name == k("get_project_notes")) {
        if (!args.isEmpty()) return reject("INVALID_ARGUMENT", k("Project notes inspection takes no arguments."));
        return finish(notesReadback(notesWidget(), state.value(k("documentNotes")).toString()));
    }
    if (name == k("edit_project_notes")) {
        auto *widget = notesWidget();
        if (!widget) return reject("GUI_REQUIRED", k("Live note editing requires the native NotesWidget."));
        const auto before = notesReadback(widget);
        if (args.value(k("expectedNotes")) != before.value(k("notesToken"))) return reject("STALE_NOTES", k("Native notes changed; inspect them again."));
        const QString operation = args.value(k("operation")).toString();
        QStringList allowed{k("expectedState"), k("expectedNotes"), k("operation")};
        if (operation == k("replace"))
            allowed += {k("text")};
        else if (operation == k("insert"))
            allowed += {k("start"), k("text")};
        else if (operation == k("remove"))
            allowed += {k("start"), k("length")};
        else if (operation == k("format"))
            allowed += {k("start"), k("length"), k("bold"), k("italic"), k("underline")};
        else if (operation == k("add_timecode"))
            allowed += {k("start"), k("binId"), k("sequenceId"), k("frame")};
        else if (operation != k("undo") && operation != k("redo"))
            return reject("INVALID_ARGUMENT", k("Unknown native note operation."));
        for (auto entry = args.begin(); entry != args.end(); ++entry)
            if (!allowed.contains(entry.key())) return reject("INVALID_ARGUMENT", k("Argument does not apply to the note operation."));
        if (operation == k("undo") || operation == k("redo")) {
            if (!(operation == k("undo") ? widget->document()->isUndoAvailable() : widget->document()->isRedoAvailable()))
                return reject("NO_HISTORY", k("No native notes history in this direction."));
            if (operation == k("undo"))
                widget->undo();
            else
                widget->redo();
            pCore->currentDoc()->setModified(true);
            return finish(notesReadback(widget));
        }
        QString plain = widget->toPlainText(), value;
        if (plain.size() > 131072) return reject("LIMIT", k("Native notes exceed this editing operation's text budget."));
        if (widget->document()->characterCount() - 1 != plain.size())
            return reject("UNSUPPORTED_NOTES", k("Native rich-note structure does not have a one-to-one plain-text range mapping."));
        int start = 0, length = 0;
        if (operation == k("replace"))
            length = plain.size();
        else if (!Mcp::integer(args, k("start"), 0, plain.size(), start) ||
                 ((operation == k("remove") || operation == k("format")) && !Mcp::integer(args, k("length"), 1, plain.size() - start, length)))
            return reject("INVALID_ARGUMENT", k("Use a valid explicit UTF16 text range."));
        if (!boundary(plain, start) || !boundary(plain, start + length)) return reject("INVALID_ARGUMENT", k("A note range cannot split a surrogate pair."));
        QTextCursor cursor(widget->document());
        cursor.setPosition(start);
        cursor.setPosition(start + length, QTextCursor::KeepAnchor);
        QTextCharFormat format;
        if (operation == k("format")) {
            bool any = false;
            for (const auto &field : {k("bold"), k("italic"), k("underline")})
                if (args.contains(field)) {
                    if (!args.value(field).isBool()) return reject("INVALID_ARGUMENT", k("Note format flags must be boolean."));
                    any = true;
                    if (field == k("bold"))
                        format.setFontWeight(args.value(field).toBool() ? QFont::Bold : QFont::Normal);
                    else if (field == k("italic"))
                        format.setFontItalic(args.value(field).toBool());
                    else
                        format.setFontUnderline(args.value(field).toBool());
                }
            if (!any) return reject("INVALID_ARGUMENT", k("Supply a note formatting flag."));
        } else if (operation == k("add_timecode")) {
            int frame = -1;
            if (!Mcp::integer(args, k("frame"), 0, 10000000, frame)) return reject("INVALID_ARGUMENT", k("Use a bounded explicit timecode frame."));
            QString target, label;
            if (args.contains(k("binId"))) {
                QString id;
                if (!text(args.value(k("binId")), id, 128)) return reject("INVALID_ARGUMENT", k("Use an explicit native source ID."));
                const auto source = pCore->projectItemModel()->hasClip(id) ? pCore->projectItemModel()->getClipByBinID(id) : nullptr;
                if (!source || !source->statusReady() || frame >= source->getFramePlaytime() || args.contains(k("sequenceId")))
                    return reject("INVALID_ARGUMENT", k("Use a ready native source frame and no sequenceId."));
                target = pCore->projectItemModel()->getBinClipUuid(id) + k("#") + QString::number(frame);
                label = source->clipName() + k(" ");
            } else {
                QString sequenceId;
                if (!text(args.value(k("sequenceId")), sequenceId, 128))
                    return reject("INVALID_ARGUMENT", k("Use an explicit sequence UUID."));
                const QUuid uuid(sequenceId);
                if (uuid.isNull()) return reject("INVALID_ARGUMENT", k("Use an existing explicit sequence and frame."));
                const auto timeline = pCore->currentDoc()->getTimeline(uuid, true);
                if (!timeline || frame > timeline->duration())
                    return reject("INVALID_ARGUMENT", k("Use an existing explicit sequence and frame."));
                target = uuid.toString() + k("!") + QString::number(frame);
            }
            value = label + pCore->timecode().getTimecodeFromFrames(frame);
            format.setAnchor(true);
            format.setAnchorHref(target);
        } else if (operation == k("replace") || operation == k("insert")) {
            if (!text(args.value(k("text")), value, 131072, true)) return reject("INVALID_ARGUMENT", k("Use bounded plain note text."));
        }
        if (plain.size() - length + value.size() > 131072) return reject("LIMIT", k("The resulting note exceeds its editing text budget."));
        cursor.beginEditBlock();
        if (operation == k("format"))
            cursor.mergeCharFormat(format);
        else if (operation == k("remove"))
            cursor.removeSelectedText();
        else
            cursor.insertText(value, format);
        cursor.endEditBlock();
        pCore->currentDoc()->setModified(true);
        return finish(notesReadback(widget));
    }
    if (name == k("inspect_unused_sources") || name == k("clean_project")) {
        const QStringList allowed = name == k("inspect_unused_sources")
                                        ? QStringList{}
                                        : QStringList{k("expectedState"), k("cleanupToken"), k("binIds")};
        for (auto entry = args.begin(); entry != args.end(); ++entry)
            if (!allowed.contains(entry.key())) return reject("INVALID_ARGUMENT", k("Argument does not apply to source cleanup."));
        const auto prepared = cleanupState();
        if (name == k("inspect_unused_sources")) return finish({{k("sources"), prepared.eligible}, {k("cleanupToken"), prepared.token}});
        const auto values = args.value(k("binIds"));
        if (args.value(k("cleanupToken")).toString() != prepared.token) return reject("STALE_CLEANUP", k("Inspect current unused sources again."));
        if (!values.isArray() || values.toArray().isEmpty() || values.toArray().size() > 512)
            return reject("INVALID_ARGUMENT", k("Provide 1-512 explicit unused source IDs."));
        QSet<QString> selected;
        QList<std::shared_ptr<ProjectClip>> clips;
        for (const auto &entry : values.toArray()) {
            const QString id = entry.toString();
            const auto clip = prepared.sources.value(id);
            if (!entry.isString() || selected.contains(id) || !clip || (!clip->statusReady() && clip->clipStatus() != FileStatus::StatusMissing))
                return reject("INVALID_BIN_ITEM", k("Every ID must be a unique attached unused source ready for cleanup."));
            selected.insert(id);
            clips.append(clip);
        }
        Fun undo = [] { return true; }, redo = [] { return true; };
        for (const auto &clip : clips)
            if (!pCore->projectItemModel()->requestBinClipDeletion(clip, undo, redo)) {
                const bool restored = undo();
                return reject(restored ? "EDIT_FAILED" : "ROLLBACK_FAILED", k("Native bin cleanup failed; inspect state before any retry."));
            }
        pCore->pushUndo(undo, redo, k("MCP remove exact unused media"));
        return finish({{k("removedBinIds"), values}, {k("sourceFilesPreserved"), true}, {k("undoable"), true}});
    }
    return {};
}
} // namespace McpProjectExtras
