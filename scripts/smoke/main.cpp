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
    QGuiApplication app(argc, argv);
    if (QString::fromLatin1(qVersion()) != QStringLiteral("6.10.1"))
        return 1;
    if (!QSslSocket::availableBackends().contains(QStringLiteral("openssl"))
        || !QSslSocket::availableBackends().contains(QStringLiteral("securetransport")))
        return 2;
    for (const auto &backend : {"openssl", "securetransport"}) {
        if (!QSslSocket::setActiveBackend(QString::fromLatin1(backend)) || !QSslSocket::supportsSsl())
            return 3;
    }
    auto database = QSqlDatabase::addDatabase(QStringLiteral("QSQLITE"));
    database.setDatabaseName(QStringLiteral(":memory:"));
    if (!database.open())
        return 4;
    QQmlEngine engine;
    QQmlComponent component(&engine, QUrl(QStringLiteral("qrc:/qt/qml/StoreSmoke/Main.qml")));
    auto *object = component.create();
    if (!object) {
        qWarning() << component.errors();
        return 5;
    }
    delete object;
    qInfo() << "Qt SDK relocation smoke passed" << QLibraryInfo::path(QLibraryInfo::PrefixPath)
            << QMediaDevices::audioOutputs().size();
    return 0;
}
