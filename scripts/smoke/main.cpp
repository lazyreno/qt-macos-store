#include <QGuiApplication>
#include <QLibraryInfo>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QSqlDatabase>
#include <QSslSocket>
#include <QMediaDevices>
#include <QAudioDevice>
#include <QDebug>

int main(int argc, char **argv)
{
    if (argc != 2 || (QString::fromLatin1(argv[1]) != QStringLiteral("openssl")
                      && QString::fromLatin1(argv[1]) != QStringLiteral("securetransport"))) {
        qCritical() << "Usage:" << argv[0] << "openssl|securetransport";
        return 6;
    }
    const auto backend = QString::fromLatin1(argv[1]);
    QGuiApplication app(argc, argv);
    if (QString::fromLatin1(qVersion()) != QStringLiteral("6.10.1")) {
        qCritical() << "Unexpected Qt version:" << qVersion();
        return 1;
    }
    if (!QSslSocket::availableBackends().contains(QStringLiteral("openssl"))
        || !QSslSocket::availableBackends().contains(QStringLiteral("securetransport"))) {
        qCritical() << "Required TLS backends missing:" << QSslSocket::availableBackends();
        return 2;
    }
    if (!QSslSocket::setActiveBackend(backend) || !QSslSocket::supportsSsl()
        || QSslSocket::activeBackend() != backend) {
        qCritical() << "TLS backend initialization failed:" << backend;
        return 3;
    }
    auto database = QSqlDatabase::addDatabase(QStringLiteral("QSQLITE"));
    database.setDatabaseName(QStringLiteral(":memory:"));
    if (!database.open()) {
        qCritical() << "SQLite initialization failed";
        return 4;
    }
    QQmlEngine engine;
    QQmlComponent component(&engine, QUrl(QStringLiteral("qrc:/qt/qml/StoreSmoke/Main.qml")));
    auto *object = component.create();
    if (!object) {
        qWarning() << component.errors();
        return 5;
    }
    delete object;
    qInfo() << "Qt SDK relocation smoke passed" << "TLS:" << backend
            << QLibraryInfo::path(QLibraryInfo::PrefixPath)
            << QMediaDevices::audioOutputs().size();
    return 0;
}
