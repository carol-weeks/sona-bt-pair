{ pkgs ? import <nixpkgs> {} }:
let py = pkgs.python3.withPackages (p: [ p.pygobject3 ]);
in pkgs.stdenv.mkDerivation {
  pname = "sona-bt-pair";
  version = "1.0";
  src = ./sona-bt-pair.py;
  dontUnpack = true;
  nativeBuildInputs = [ pkgs.wrapGAppsHook3 pkgs.gobject-introspection ];
  buildInputs = [ pkgs.gtk3 py ];
  installPhase = ''
    install -Dm755 $src $out/bin/sona-bt-pair
    substituteInPlace $out/bin/sona-bt-pair --replace-fail "#!/usr/bin/env python3" "#!${py}/bin/python3"
    install -Dm755 ${./pair-now.sh} $out/bin/sona-bt-pair-now
    substituteInPlace $out/bin/sona-bt-pair-now \
      --replace-fail "#!/usr/bin/env bash" "#!${pkgs.bash}/bin/bash" \
      --replace-fail "@helper@" "$out/bin/sona-bt-pair"
  '';
  preFixup = ''
    gappsWrapperArgs+=(--suffix PATH : ${pkgs.speechd}/bin)
    # pair-now uses the system tools first, with these as a fallback.
    sed -i "2i export PATH=\"\$PATH:${pkgs.lib.makeBinPath [ pkgs.procps pkgs.util-linux pkgs.bluez pkgs.speechd pkgs.gnused pkgs.coreutils ]}\"" $out/bin/sona-bt-pair-now
  '';
}
