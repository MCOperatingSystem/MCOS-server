Name:           mcos-server
Version:        %{?app_version}%{!?app_version:0.1.0}
Release:        1%{?dist}
Summary:        Run Minecraft servers simply
License:        GPL-3.0-or-later
URL:            https://github.com/MCOperatingSystem/MCOS-server
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch
BuildRequires:  desktop-file-utils
Requires:       python3
Requires:       python3-pyqt6
# playit.gg sign-in inside the app
Requires:       python3-pyqt6-webengine
Requires:       systemd
# the certificate for the phone app
Requires:       openssl

%description
Make and run Minecraft servers (Vanilla, Paper, Fabric, NeoForge, Quilt) on this
computer: mods and plugins from Modrinth, players, backups, settings, console, and
playing with friends over the internet through playit.gg.

%prep
%autosetup

%build

%install
packaging/install.sh %{buildroot} %{version}

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/mcos-server.desktop

%files
%license LICENSE
%doc README.md
%{_bindir}/mcos-server
%{_prefix}/lib/mcos-server/
%{_userunitdir}/mcos-server@.service
%{_userunitdir}/mcos-server-backup@.service
%{_userunitdir}/mcos-server-backup@.timer
%{_userunitdir}/mcos-server-playit.service
%{_userunitdir}/mcos-server-phone.service
%{_datadir}/applications/mcos-server.desktop
%{_datadir}/icons/hicolor/scalable/apps/mcos-server.svg
%{_datadir}/mcos-server/
