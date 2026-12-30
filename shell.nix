{ pkgs ? import <nixpkgs> {} }:
pkgs.mkShell {
  nativeBuildInputs = [ pkgs.wrapGAppsHook4 pkgs.gobject-introspection ];
  buildInputs = [
    (pkgs.python3.withPackages (p: [ p.pygobject3 ]))
    pkgs.gtk4 pkgs.libadwaita pkgs.webkitgtk_6_0
    pkgs.glib-networking pkgs.adwaita-icon-theme
    pkgs.gst_all_1.gstreamer pkgs.gst_all_1.gst-plugins-base
    pkgs.gst_all_1.gst-plugins-good pkgs.gst_all_1.gst-plugins-bad
    pkgs.gst_all_1.gst-libav
    pkgs.intel-media-driver    # VA-API драйвер Intel (HD 530) — в GStreamer 1.28 vaapi в gst-plugins-bad
    pkgs.libva
    pkgs.tor          # встроенный VPN-режим (кнопка VPN)
    pkgs.librsvg      # значки
  ];
  shellHook = ''
    export GIO_EXTRA_MODULES=${pkgs.glib-networking}/lib/gio/modules
    export XDG_DATA_DIRS=$GSETTINGS_SCHEMAS_PATH:$XDG_DATA_DIRS
    export LIBVA_DRIVER_NAME=iHD
    export GST_PLUGIN_PATH_1_0="${pkgs.gst_all_1.gst-plugins-base}/lib/gstreamer-1.0:${pkgs.gst_all_1.gst-plugins-good}/lib/gstreamer-1.0:${pkgs.gst_all_1.gst-plugins-bad}/lib/gstreamer-1.0:${pkgs.gst_all_1.gst-libav}/lib/gstreamer-1.0"
    export GST_PLUGIN_FEATURE_RANK="vah264dec:MAX,vah265dec:MAX,vavp9dec:MAX,vaav1dec:MAX,vajpegdec:MAX"
  '';
}
