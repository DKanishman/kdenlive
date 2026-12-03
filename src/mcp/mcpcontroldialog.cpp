/*
    SPDX-FileCopyrightText: 2026 Kdenlive contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#include "mcpcontroldialog.h"
#include "mainwindow.h"
#include "mcplocalcontrols.h"
#include "mcpserver.h"

#include <KConfigGroup>
#include <KLocalizedString>
#include <KSharedConfig>
#include <KXMLGUIFactory>
#include <QAction>
#include <QApplication>
#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QLabel>
#include <QLineEdit>
#include <QMenu>
#include <QMenuBar>
#include <QPushButton>
#include <QThread>
#include <QTimer>

namespace {
QString modeId(McpAccess::Mode mode)
{
    const auto name = McpAccess::modeName(mode);
    return QString::fromLatin1(name.data(), name.size());
}

class McpControlDialog : public QDialog
{
public:
    McpControlDialog(MainWindow &window, const std::optional<QString> &socket, McpAccess::Mode access, const McpFileGrants &grants)
        : QDialog(&window)
        , m_config(KSharedConfig::openConfig(), QStringLiteral("MCP"))
        , m_commandLine(socket.has_value())
        , m_previousDialogMode(QApplication::testAttribute(Qt::AA_DontUseNativeDialogs))
        , m_grants(grants)
    {
        setObjectName(QStringLiteral("mcpControlDialog"));
        setProperty(McpLocalControls::Property, true);
        setWindowTitle(i18n("MCP Control"));
        setMinimumWidth(460);

        auto *form = new QFormLayout(this);
        m_status = new QLabel(this);
        m_status->setObjectName(QStringLiteral("mcpStatus"));
        form->addRow(i18n("Status"), m_status);

        m_socket = new QLineEdit(this);
        m_socket->setObjectName(QStringLiteral("mcpSocket"));
        m_socket->setText(socket.value_or(QStringLiteral("kdenlive-mcp-local-%1").arg(QCoreApplication::applicationPid())));
        m_socket->setToolTip(i18n("The local socket name to use in the MCP client's connection settings."));
        form->addRow(i18n("&Local socket"), m_socket);

        m_access = new QComboBox(this);
        m_access->setObjectName(QStringLiteral("mcpAccess"));
        m_access->addItem(i18n("Read-only"), modeId(McpAccess::Mode::ReadOnly));
        m_access->addItem(i18n("Edit"), modeId(McpAccess::Mode::Edit));
        m_access->addItem(i18n("Interactive"), modeId(McpAccess::Mode::Interactive));
        const auto preferredMode = m_commandLine ? modeId(access) : m_config.readEntry("AccessMode", modeId(McpAccess::Mode::ReadOnly));
        m_access->setCurrentIndex(qMax(0, m_access->findData(preferredMode)));
        m_access->setToolTip(i18n("Read-only allows inspection. Edit allows typed editing. Interactive also allows clients to operate the editor UI."));
        form->addRow(i18n("&Access"), m_access);
        if (!m_grants.roots().isEmpty()) {
            auto *roots = new QLabel(m_grants.roots().join(QLatin1Char('\n')), this);
            roots->setTextFormat(Qt::PlainText);
            roots->setWordWrap(true);
            roots->setTextInteractionFlags(Qt::TextSelectableByMouse | Qt::TextSelectableByKeyboard);
            form->addRow(i18n("Allowed folders"), roots);
        }

        m_autoStart = new QCheckBox(i18n("&Start MCP with Kdenlive"), this);
        m_autoStart->setChecked(m_config.readEntry("AutoStart", false));
        m_autoStart->setToolTip(i18n("Applies on the next regular launch. Use Force Enable or Force Disable to change the current session."));
        form->addRow(m_autoStart);
        if (m_commandLine) {
            auto *note = new QLabel(i18n("The launch command sets the socket, access and allowed folders for this session."), this);
            note->setWordWrap(true);
            form->addRow(note);
        }

        m_error = new QLabel(this);
        m_error->setTextFormat(Qt::PlainText);
        m_error->setWordWrap(true);
        m_error->setTextInteractionFlags(Qt::TextSelectableByMouse | Qt::TextSelectableByKeyboard);
        m_error->hide();
        form->addRow(m_error);

        auto *buttons = new QDialogButtonBox(QDialogButtonBox::Close, this);
        m_enable = buttons->addButton(i18n("Force &Enable"), QDialogButtonBox::ActionRole);
        m_enable->setObjectName(QStringLiteral("mcpForceEnable"));
        m_disable = buttons->addButton(i18n("Force &Disable"), QDialogButtonBox::ActionRole);
        m_disable->setObjectName(QStringLiteral("mcpForceDisable"));
        form->addRow(buttons);

        connect(m_enable, &QPushButton::clicked, this, [this] { start(); });
        connect(m_disable, &QPushButton::clicked, this, [this] {
            m_server->stop();
            restoreDialogMode();
            updateStatus();
        });
        connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::close);
        connect(m_autoStart, &QCheckBox::toggled, this, [this](bool enabled) {
            m_config.writeEntry("AutoStart", enabled);
            m_config.sync();
        });
        connect(m_access, &QComboBox::currentIndexChanged, this, [this] {
            m_config.writeEntry("AccessMode", m_access->currentData().toString());
            m_config.sync();
        });

        auto *action = new QAction(i18n("&MCP Control…"), this);
        action->setObjectName(QStringLiteral("mcpControl"));
        auto *settings = qobject_cast<QMenu *>(window.factory()->container(QStringLiteral("settings"), &window));
        if (settings) {
            settings->addAction(action);
        } else {
            window.menuBar()->addAction(action);
        }
        connect(action, &QAction::triggered, this, [this] {
            updateStatus();
            showNormal();
            raise();
            activateWindow();
        });

        connect(&m_refresh, &QTimer::timeout, this, &McpControlDialog::updateStatus);
        m_refresh.setInterval(250);
        updateStatus();
    }

    ~McpControlDialog() override { restoreDialogMode(); }

    bool start()
    {
        const auto name = m_access->currentData().toString().toLatin1();
        const auto mode = McpAccess::parseMode({name.constData(), std::size_t(name.size())}).value_or(McpAccess::Mode::ReadOnly);
        auto server = std::make_unique<KdenliveMcpServer>(nullptr, mode, m_grants);
        QString error;
        const bool started = server->start(m_socket->text(), &error);
        if (started) {
            QApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
            m_server = std::move(server);
        } else {
            qWarning().noquote() << "Cannot start MCP endpoint:" << error;
        }
        m_error->setText(started ? QString() : i18n("Cannot start MCP. %1", error));
        m_error->setVisible(!started);
        updateStatus();
        return started;
    }

    bool autoStart() const { return m_autoStart->isChecked(); }

private:
    void restoreDialogMode() const { QApplication::setAttribute(Qt::AA_DontUseNativeDialogs, m_previousDialogMode); }

    void updateStatus()
    {
        const bool listening = m_server && m_server->isListening();
        // A nested editor event loop can still be unwinding an MCP handler.
        // Closing the transport is immediate. Destroy the server at the outer loop.
        if (m_server && !listening && QThread::currentThread()->loopLevel() <= 1) m_server.reset();

        if (listening) {
            m_status->setText(m_server->hasClient() ? i18n("Listening. Client connected.") : i18n("Listening. Waiting for a client."));
        } else {
            m_status->setText(m_server ? i18n("Stopping") : i18n("Disabled"));
        }
        m_socket->setReadOnly(m_commandLine || bool(m_server));
        m_access->setEnabled(!m_commandLine && !m_server);
        m_enable->setEnabled(!m_server);
        m_disable->setEnabled(listening);

        if (m_server && !m_refresh.isActive()) m_refresh.start();
        if (!m_server) m_refresh.stop();
    }

    KConfigGroup m_config;
    const bool m_commandLine;
    const bool m_previousDialogMode;
    const McpFileGrants m_grants;
    QTimer m_refresh;
    std::unique_ptr<KdenliveMcpServer> m_server;
    QLabel *m_status;
    QLineEdit *m_socket;
    QComboBox *m_access;
    QCheckBox *m_autoStart;
    QLabel *m_error;
    QPushButton *m_enable;
    QPushButton *m_disable;
};
}

int runMcpEditor(QApplication &app, MainWindow &window, const std::optional<QString> &socket, McpAccess::Mode access, const McpFileGrants &grants)
{
#if !defined(Q_OS_WIN) && !defined(Q_OS_LINUX)
    if (!socket) return app.exec();
#endif
    McpControlDialog control(window, socket, access, grants);
    if (socket) {
        if (!control.start()) return EXIT_FAILURE;
    } else if (control.autoStart()) {
        control.start();
    }
    return app.exec();
}
