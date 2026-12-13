// Copy a GVfs URI to a local path as the calling user.
// Used by gio-view for admin:// files: GIO CLI tools are not installed in the
// desktop PATH, and gio copy does not mount an admin location by itself.
const Gio = imports.gi.Gio;
const GLib = imports.gi.GLib;

const [uri, dest] = ARGV;
if (!uri || !dest) {
  printerr('usage: gio-uri-copy URI DEST');
  imports.system.exit(2);
}

const source = Gio.File.new_for_uri(uri);
const operation = new Gio.MountOperation();
operation.connect('ask-password', (op, message, user, domain, flags) => {
  printerr('authentication required: ' + message);
  op.reply(Gio.MountOperationResult.ABORTED);
});

const loop = new GLib.MainLoop(null, false);
let exitCode = 1;

function fail(error) {
  printerr(error && error.message ? error.message : String(error));
  loop.quit();
}

source.mount_enclosing_volume(Gio.MountMountFlags.NONE, operation, null, (file, result) => {
  try {
    file.mount_enclosing_volume_finish(result);
  } catch (error) {
    if (!error.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.ALREADY_MOUNTED)) {
      fail(error);
      return;
    }
  }

  let input;
  let output;
  try {
    input = file.read(null);
    output = Gio.File.new_for_path(dest).replace(
      null, false, Gio.FileCreateFlags.REPLACE_DESTINATION, null
    );
  } catch (error) {
    fail(error);
    return;
  }

  try {
    while (true) {
      const bytes = input.read_bytes(64 * 1024, null);
      if (bytes.get_size() === 0) {
        break;
      }
      output.write_bytes(bytes, null);
    }
    output.close(null);
    input.close(null);
  } catch (error) {
    fail(error);
    return;
  }

  exitCode = 0;
  loop.quit();
});

loop.run();
imports.system.exit(exitCode);