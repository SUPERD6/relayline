# 三件小活

一件一件来。每一件：先写 `X.py`，用 `python -m py_compile X.py` 看有没有写错，再写测试 `test_X.py`，用 `python -m pytest -q test_X.py` 跑过了，才做下一件。只用 Python 标准库。不要提交 Git。

看文件、改文件用你自带的工具。跑命令只用上面两种，加上 `git status`、`git diff`；`ccx` 给你看的材料里写着的命令，也可以用。一次只跑一条，不接别的命令，不把输出转存成文件。别的命令可能会被拒绝，换个办法接着做就行。

1. `a.py`：`slug(title)`，标题变网址短名。字母变小写，连续的非字母数字换成一个 `-`，头尾不留 `-`。`slug("Hello,  World!")` 得 `"hello-world"`。去掉以后什么都不剩，抛 `ValueError`。测试写在 `test_a.py`。
2. `b.py`：`words(text)`，数每个词出现几次，返回字典。词是连着的英文字母，不分大小写，键用小写。`words("The cat. the dog")` 得 `{"the": 2, "cat": 1, "dog": 1}`。测试写在 `test_b.py`。
3. `c.py`：`wrap(text, n)`，按空格断开，折成每行最多 n 个字符，返回行的列表。一个词比 n 长就自己占一行，不拆。`n` 小于 1 抛 `ValueError`。`wrap("aa bb cccc", 5)` 得 `["aa bb", "cccc"]`。测试写在 `test_c.py`。
