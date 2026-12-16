cmake_minimum_required(VERSION 3.22)
project(QtStoreSmoke LANGUAGES CXX)
find_package(Qt6 6.10.1 EXACT REQUIRED COMPONENTS
    Core Gui Widgets Network Sql Concurrent Test Qml Quick QuickControls2 OpenGL Svg Multimedia LinguistTools
    Charts QuickTimeline Quick3D SpatialAudio WebSockets)
qt_standard_project_setup(REQUIRES 6.10)
qt_add_executable(qt-store-smoke main.cpp)
set_target_properties(qt-store-smoke PROPERTIES MACOSX_BUNDLE FALSE)
qt_add_qml_module(qt-store-smoke URI StoreSmoke VERSION 1.0 QML_FILES Main.qml)
target_link_libraries(qt-store-smoke PRIVATE
    Qt6::Gui Qt6::Widgets Qt6::Network Qt6::Sql Qt6::Concurrent Qt6::Test Qt6::Quick
    Qt6::QuickControls2 Qt6::OpenGL Qt6::Svg Qt6::Multimedia
    Qt6::Charts Qt6::QuickTimeline Qt6::Quick3D Qt6::SpatialAudio Qt6::WebSockets)
