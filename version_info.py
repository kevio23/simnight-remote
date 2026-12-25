"""Write the Windows version details for an exe, so Windows and antivirus tools can
say what it is:  python version_info.py SimNight "Sim Night leaderboard" 0.1.50 out.txt"""
import sys

name, description, version, out = sys.argv[1:5]
nums = tuple(int(x) for x in version.split(".")) + (0,)
open(out, "w", encoding="utf-8").write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable("040904B0", [
      StringStruct("CompanyName", "SimNight"),
      StringStruct("FileDescription", {description!r}),
      StringStruct("FileVersion", {version!r}),
      StringStruct("InternalName", {name!r}),
      StringStruct("OriginalFilename", {name + ".exe"!r}),
      StringStruct("ProductName", "SimNight"),
      StringStruct("ProductVersion", {version!r})])]),
    VarFileInfo([VarStruct("Translation", [0x0409, 1200])])
  ]
)
""")
