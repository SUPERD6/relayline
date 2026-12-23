- The hooks of submodules and of the other working trees are compared too, in the folder `core.hooksPath` names there
  (docs/features.md says where not). A hook that one of these folders of the same repository already had, word for word,
  does not count, so `npm install` with husky in a new worktree stops nothing.
