{ pkgs ? import <nixpkgs> {} }:
let py = pkgs.python3.withPackages (p: [ p.pygobject3 ]);
in pkgs.stdenv.mkDerivation {
  pname = "sona-bt-pair";
  version = "1.2";
  src = pkgs.lib.cleanSource ./.;
  nativeBuildInputs = [ pkgs.wrapGAppsHook3 pkgs.gobject-introspection ];
  buildInputs = [ pkgs.gtk3 py ];
  dontBuild = true;
  installPhase = ''
    install -Dm755 sona-bt-pair.py $out/bin/sona-bt-pair
    substituteInPlace $out/bin/sona-bt-pair --replace-fail "#!/usr/bin/env python3" "#!${py}/bin/python3"
    install -Dm644 phone_link.py $out/lib/sona-bt-pair/phone_link.py
    install -Dm755 pair-now.sh $out/bin/sona-bt-pair-now
    substituteInPlace $out/bin/sona-bt-pair-now \
      --replace-fail "#!/usr/bin/env bash" "#!${pkgs.bash}/bin/bash" \
      --replace-fail "@helper@" "$out/bin/sona-bt-pair"
  '';
  preFixup = ''
    # speech, the pairing tools, UxPlay (iPhone screen) and scrcpy + adb (Android).
    gappsWrapperArgs+=(--suffix PATH : ${pkgs.lib.makeBinPath [ pkgs.speechd pkgs.procps pkgs.util-linux pkgs.uxplay pkgs.scrcpy pkgs.android-tools ]})
    # pair-now uses the system tools first, with these as a fallback.
    sed -i "2i export PATH=\"\$PATH:${pkgs.lib.makeBinPath [ pkgs.procps pkgs.util-linux pkgs.bluez pkgs.speechd pkgs.gnused pkgs.coreutils ]}\"" $out/bin/sona-bt-pair-now
  '';
}
