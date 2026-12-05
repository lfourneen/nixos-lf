{ pkgs, ... }:

{
  home.packages = with pkgs; [
    gjs
    imv
    mangohud
    mpv
    pkgs.unstable.epic-games-launcher
    scrcpy
    waywallen
  ] ++ pkgs.lib.optional (pkgs ? bilibili) pkgs.bilibili;
}
