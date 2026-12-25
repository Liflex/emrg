from tests.test_fork_trees import repository
from emrg.fork.trees import git
from emrg.fork.publication import preview_publication, publish


def test_same_tree_different_history(tmp_path):
    repo,base = repository(tmp_path)
    (repo/"private.env").write_text("synthetic")
    git(repo,"add",".")
    git(repo,"commit","-m","not for publication")
    git(repo,"rm","private.env")
    git(repo,"commit","-m","remove")
    tip = git(repo,"rev-parse","HEAD")
    git(repo,"remote","add","origin",tmp_path/"destination")
    dirty = preview_publication(repo,"origin",base,tip)
    clean = preview_publication(repo,"origin",base,base)
    assert dirty["tree"] == clean["tree"]
    assert dirty["blocked"] and not clean["blocked"]
    assert publish(clean,{"destination":"different"}) == "denied"
    assert git(repo,"rev-parse","HEAD")==tip
