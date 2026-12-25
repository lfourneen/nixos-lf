{ pkgs, ... }:

{
  home.packages = with pkgs; [
    gjs
    mangohud
    scrcpy
  ] ++ pkgs.lib.optional (pkgs ? bilibili) pkgs.bilibili;
}
