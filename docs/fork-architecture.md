# Local fork runtime

The launcher selects one installation under LocalAppData. Its control database, profiles and projects live outside source trees. The controller alone changes bindings, decisions and active generation. Clients reference installation, project and session IDs. Worktree paths are replaceable bindings. A missing tree does not delete history or authorize another working folder.

The upstream layout is retained for compatibility tests. Fork processes explicitly select EMRG_FORK_HOME before importing the application. No migration from another installation is permitted.
