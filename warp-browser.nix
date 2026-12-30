{ pkgs ? import <nixpkgs> {} }:
let
  py = pkgs.python3.withPackages (p: [ p.pygobject3 ]);
  gstPath = pkgs.lib.concatStringsSep ":" [
    "${pkgs.gst_all_1.gstreamer}/lib/gstreamer-1.0"
    "${pkgs.gst_all_1.gst-plugins-base}/lib/gstreamer-1.0"
    "${pkgs.gst_all_1.gst-plugins-good}/lib/gstreamer-1.0"
    "${pkgs.gst_all_1.gst-plugins-bad}/lib/gstreamer-1.0"
    "${pkgs.gst_all_1.gst-libav}/lib/gstreamer-1.0"
  ];
  rank = "vah264dec:MAX,vah265dec:MAX,vavp9dec:MAX,vaav1dec:MAX,vajpegdec:MAX";
  giPkgs = [
    pkgs.glib.out pkgs.gdk-pixbuf pkgs.graphene pkgs.harfbuzz pkgs.pango.out
    pkgs.gtk4 pkgs.librsvg pkgs.gobject-introspection pkgs.libadwaita
    pkgs.libsoup_3 pkgs.webkitgtk_6_0 pkgs.gsettings-desktop-schemas
    pkgs.gst_all_1.gstreamer.out pkgs.gst_all_1.gst-plugins-base.out pkgs.gst_all_1.gst-plugins-bad.out
  ];
  typelib = pkgs.lib.makeSearchPath "lib/girepository-1.0" giPkgs;
in
pkgs.stdenv.mkDerivation {
  pname = "warp-browser";
  version = "0.9.31";
  src = ./.;

  nativeBuildInputs = [ pkgs.makeWrapper ];

  buildInputs = [
    py
    pkgs.gtk4 pkgs.libadwaita pkgs.webkitgtk_6_0
    pkgs.glib-networking pkgs.adwaita-icon-theme
    pkgs.gst_all_1.gstreamer pkgs.gst_all_1.gst-plugins-base
    pkgs.gst_all_1.gst-plugins-good pkgs.gst_all_1.gst-plugins-bad
    pkgs.gst_all_1.gst-libav
    pkgs.intel-media-driver pkgs.libva
    pkgs.tor pkgs.librsvg
  ];

  installPhase = ''
    mkdir -p $out/share/warp-browser $out/bin
    cp -r src/warp $out/share/warp-browser/
    ${py}/bin/python3 -m compileall -q --invalidation-mode unchecked-hash $out/share/warp-browser/warp

    install -Dm644 data/icons/warp-browser-512.png $out/share/icons/hicolor/512x512/apps/dev.warp.Browser.png
    install -Dm644 data/icons/warp-browser-256.png $out/share/icons/hicolor/256x256/apps/dev.warp.Browser.png
    install -Dm644 data/icons/warp-browser-128.png $out/share/icons/hicolor/128x128/apps/dev.warp.Browser.png
    install -Dm644 data/icons/warp-browser-64.png  $out/share/icons/hicolor/64x64/apps/dev.warp.Browser.png
    install -Dm644 data/icons/warp-browser-48.png  $out/share/icons/hicolor/48x48/apps/dev.warp.Browser.png
    install -Dm644 data/dev.warp.Browser.desktop $out/share/applications/dev.warp.Browser.desktop

    makeWrapper ${py}/bin/python3 $out/bin/warp-browser \
      --prefix PYTHONPATH : "$out/share/warp-browser" \
      --prefix GST_PLUGIN_PATH_1_0 : "${gstPath}" \
      --prefix GST_PLUGIN_PATH : "${gstPath}" \
      --prefix GIO_EXTRA_MODULES : "${pkgs.glib-networking}/lib/gio/modules" \
      --prefix GI_TYPELIB_PATH : "${typelib}" \
      --prefix XDG_DATA_DIRS : "${pkgs.adwaita-icon-theme}/share:${pkgs.gtk4}/share:${pkgs.gsettings-desktop-schemas}/share" \
      --prefix GSETTINGS_SCHEMA_DIR : "${pkgs.gtk4}/share/gsettings-schemas/${pkgs.gtk4.name}/glib-2.0/schemas:${pkgs.gsettings-desktop-schemas}/share/gsettings-schemas/${pkgs.gsettings-desktop-schemas.name}/glib-2.0/schemas:${pkgs.libadwaita}/share/gsettings-schemas/${pkgs.libadwaita.name}/glib-2.0/schemas" \
      --set LIBVA_DRIVER_NAME iHD \
      --set GST_PLUGIN_FEATURE_RANK "${rank}" \
      --add-flags "-m warp.main"
  '';

  meta = with pkgs.lib; {
    description = "WARP Browser — личный браузер на WebKitGTK (GTK4, тема glass)";
    license = licenses.mit;
    platforms = platforms.linux;
    mainProgram = "warp-browser";
  };
}
