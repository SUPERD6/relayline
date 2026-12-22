- DeepSeek Harness (`--to dsh`): a permission default the person saved in it ("Full access") no longer wins over the read-only or write
  mode ccx asks for. Found by reading its source, 0.2.1-rc.3 and 0.3.0-rc.4; tested with a stand-in, not with the real program. A run
  that ended early says why in one word (`turn ended: aborted`).
