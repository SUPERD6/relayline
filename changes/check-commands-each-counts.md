- What a `--check` covers is read from each of its commands also when `&` or a new line stands between them, as they are run. Before, all
  behind the first one was taken for its arguments, so a check that ran something else beside the tests could count as tests alone, and
  test files of the second command were missed. Remarks and the text of a here-document are no commands.
