"""Pinned, offline synthetic fixtures; no archive dependency."""
import hashlib
import stat
from pathlib import Path

SHA256 = (
    "73fbac1b79411ad7d77f71d4ca52b73dc46470d21e85ac584a5c0ee31d6f6990",
    "f2ee6a1cc9370019e0e2b9074d67ad5eeacca4b5830ad8f06b639ba98615672c",
    "abd5912ac68cd5faddfd45569ddc69dbe5939b447633ceb5c8039db04f98e5a9",
    "47c28a7a05969cbe449cb2fa47428c8f64905235dcb664e04fca5625d1ef843c",
    "218017c616765b5779cf3baffb49ce4fd01c3c259fdb2a8b08f62722f572a82c",
    "c24c8bd1d55b6ea7306d6aaf5b0bec0dc6f095e28a13be05ee08aae1359fb48e",
    "0dd65448252913f52929b0722956b6c9279bf28cf9f280fe3260ccbdabf005c8",
    "7443d4c837eb7c9a9db7808691e85f1e2558b971f32d4897a27f8b4b125e3b80",
    "c9993380cf9d92f8f2cac39034401424035da6067e7bd9fc5315ddf096c77827",
    "f82d00dad58126f01fc0f3dc8e1c029e033c58a61f4ff6d535ef7dc4f20ce5a4",
    "a5c0ccf7c66ae2bb999b3a1f18d7dbd21ae59125da40ffc0942a63cb93a3b1b2",
    "5859518941c116c2ca3644b04db7c8a16c2f145c8de4994fc33b34ea43f80b7a",
    "a5f2d4f8f52d8fe85e9469e00abec6cb898a678bbd43e0cdb238ede5a17b1ea9",
    "12822f61a01494c388122ecc5dfac4762b06823a10a251dc44435abc71ac09be",
    "12c0ede8decfb0ae1bec4b5099c00c07c3ada4ffa4a2d509bbe7e0520f9d860b",
    "7c711638bd29d475b11c76239284f4e3f42350cc2f4ad325caf71ffbd21d5f4f",
    "3a65367a10733f3de2918e8145dffbcb2e9822927af9841168b32a5e76531738",
    "9040b3cc83df02269cb97e30ebd48f5eabcbd39a5e9c35cd25af5836cf91534e",
    "a18144636486056104bc2c4acb489cebd3675cd581da2b0126165de7d614bf28",
    "b35a64527affa5dcaa44068d2551a2700852f5d0fda4469bb2744af067374acb",
    "60e399ea3da250776177fa2d8b703ecb814da357a89257e5fad0eeadafcbdf68",
    "29617be5120812ffe658ba17c273b107795a8e3d981cbfc1f427d89c136e3b7c",
    "a9d618e0f1dc1be7adaa7d2ed526003b1a175eada292a7ec067e4f4d49c5cc25",
    "5c47ff44e5c8534c2b46f553463ac419fff3ae0a8a1fbc1d98cbf840e898b729",
)
NAMES = tuple(f"p{n:02d}.png" for n in range(1, 25))


def direct_path(path):
    """Reject symlinks, junctions and other reparse points before resolving."""
    path = Path(path).expanduser().absolute()
    if ".." in path.parts:
        raise ValueError("Fixture paths must not be redirected")
    for component in (path, *path.parents):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Fixture paths must not contain links or reparse points")
    return path


def validate(root):
    """Validate the entire exact set, binding each filename to its digest."""
    folder = Path(root).absolute() / "kit" / "fixtures"
    try:
        direct_path(folder)
        if {p.name for p in folder.iterdir()} != set(NAMES):
            raise ValueError("Fixture set must contain exactly p01.png-p24.png")
        for name, digest in zip(NAMES, SHA256, strict=True):
            path = direct_path(folder / name)
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Fixture hash mismatch: {name}")
    except OSError as exc:
        raise ValueError("Fixture set is missing or unreadable") from exc
    return folder
