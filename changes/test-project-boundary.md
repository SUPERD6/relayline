- Tests no longer use an enclosing Git checkout or ccx project's queue when the temporary directory is inside it.
  They try the system temp folder instead and reject an explicit pytest temp base inside a project (#2172).
