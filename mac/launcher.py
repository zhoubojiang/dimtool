"""PyInstaller 入口：双击 .app 打开界面。
命令行自检：整车尺寸图.app/Contents/MacOS/dimtool --cli <PDF或文件夹> [--ai]
"""
import sys

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        from dimtool.__main__ import main as cli
        sys.exit(cli(sys.argv[2:]))
    from dimtool.gui import main
    main()
