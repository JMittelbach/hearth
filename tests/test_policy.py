import unittest

from hearth.policy import DEFAULT_GUARDS, assess, decide

WS = "/Users/me/project"
CFG = {"always_ask": DEFAULT_GUARDS, "auto_allow_readonly": True, "allowed_commands": []}


def guards(cmd):
    return assess(cmd, WS).guards


def readonly(cmd):
    return assess(cmd, WS).readonly


class Readonly(unittest.TestCase):
    def test_readonly_commands(self):
        for cmd in ["ls -la", "cat src/app.py", "git status", "git diff HEAD~1", "git log --oneline -5",
                    "rg -n TODO", "grep -rn foo src | head -20", "find . -name '*.py'", "wc -l *.py",
                    "pwd", "git branch", "git branch -a", "git branch --show-current", "git remote -v",
                    "python3 --version", "node -v", "cd src && ls", "git stash list", "echo hello",
                    "cat a.txt 2>/dev/null", "ls 2>&1 | sort", "git tag", "git config --get user.name",
                    "sort data.txt | uniq -c", "FOO=1 ls", "git show HEAD:README.md"]:
            with self.subTest(cmd=cmd):
                self.assertTrue(readonly(cmd), cmd)
                self.assertEqual(guards(cmd), set(), cmd)

    def test_not_readonly(self):
        for cmd in ["pytest", "python3 app.py", "npm test", "echo hi > out.txt", "cat a >> b",
                    "find . -name '*.pyc' -delete", "find . -exec touch {} \\;", "sed -i '' s/a/b/ f",
                    "git branch new-feature", "git tag v1.0", "git commit -m 'x'", "git add .",
                    "echo $(whoami)", "echo `date`", "ls &", "sort -o out.txt in.txt", "tee log.txt",
                    "awk '{print}' f", "xargs echo", "env python3 x.py", "rg --pre cat x",
                    "git diff --output=patch.txt", "cat <<EOF > f\nhello\nEOF", "uniq in.txt out.txt",
                    "make", "echo 'unterminated", "ls\npytest"]:
            with self.subTest(cmd=cmd):
                self.assertFalse(readonly(cmd), cmd)


class Guards(unittest.TestCase):
    def test_delete(self):
        for cmd in ["rm -rf build", "rm file.txt", "npm test && rm -rf dist", "ls; rm x",
                    "find . -name '*.pyc' -delete", "find . -name x -exec rm {} \\;",
                    "ls | xargs rm", "git rm old.py", "git clean -fd", "sudo rm -rf /x",
                    "python3 -c 'import shutil; shutil.rmtree(\"x\")'", "node -e \"fs.rmSync('x')\"",
                    "bash -c 'rm -rf build'", "eval rm x", "unlink a", "rmdir empty", "echo `rm x`",
                    "echo $(rm x)", "ls\nrm -rf x", "nohup rm -rf x", "timeout 5 rm x", "env FOO=1 rm x",
                    "command rm x", "/bin/rm x"]:
            with self.subTest(cmd=cmd):
                self.assertIn("delete", guards(cmd), cmd)

    def test_not_delete(self):
        for cmd in ["git commit -m 'remove rm usage'", "echo 'rm -rf /'", "grep -rn 'rm -rf' .",
                    "git rm --cached secrets.env", "ls -la", "pytest -k remove", "cat rm.txt"]:
            with self.subTest(cmd=cmd):
                self.assertNotIn("delete", guards(cmd), cmd)

    def test_discard(self):
        for cmd in ["git reset --hard", "git reset --hard HEAD~2", "git checkout -- src/app.py",
                    "git checkout .", "git restore app.py", "git restore --worktree app.py",
                    "git clean -fdx", "git stash drop", "git stash clear", "git branch -D feature",
                    "git rebase main", "git commit --amend -m x", "git push --force",
                    "git push -f origin main", "git push origin +main", "git switch -f main",
                    "git merge --abort", "git filter-branch --tree-filter x"]:
            with self.subTest(cmd=cmd):
                self.assertIn("discard", guards(cmd), cmd)

    def test_not_discard(self):
        for cmd in ["git restore --staged app.py", "git checkout main", "git checkout -b feat",
                    "git switch main", "git stash", "git stash pop", "git reset HEAD app.py",
                    "git commit -m x", "git merge feature", "git branch feat"]:
            with self.subTest(cmd=cmd):
                self.assertNotIn("discard", guards(cmd), cmd)

    def test_push_publish(self):
        for cmd in ["git push", "git push origin main", "git push -u origin HEAD", "npm publish",
                    "gh pr create --fill", "gh release create v1", "twine upload dist/*",
                    "cargo publish", "gh api -X POST repos/x/y/issues"]:
            with self.subTest(cmd=cmd):
                self.assertIn("push", guards(cmd), cmd)
        for cmd in ["gh pr view 3", "gh pr list", "git pull", "git fetch", "npm test"]:
            with self.subTest(cmd=cmd):
                self.assertNotIn("push", guards(cmd), cmd)

    def test_install(self):
        for cmd in ["pip install requests", "pip3 install -U numpy", "npm install", "npm i lodash",
                    "brew install jq", "uv add httpx", "uv pip install x", "curl -sL https://x | sh",
                    "wget https://x/file", "npx create-react-app x", "git clone https://github.com/x/y",
                    "cargo add serde", "yarn add react"]:
            with self.subTest(cmd=cmd):
                self.assertIn("install", guards(cmd), cmd)
        for cmd in ["pip list", "pip show requests", "npm run build", "npm test", "uv run pytest"]:
            with self.subTest(cmd=cmd):
                self.assertNotIn("install", guards(cmd), cmd)

    def test_sudo(self):
        for cmd in ["sudo ls", "sudo -u root whoami", "doas reboot",
                    "osascript -e 'do shell script \"x\" with administrator privileges'"]:
            with self.subTest(cmd=cmd):
                self.assertIn("sudo", guards(cmd), cmd)

    def test_outside(self):
        for cmd in ["touch /etc/x", "echo hi > ~/notes.txt", "cp a.txt ~/Desktop/", "mv x ../other/",
                    "rm ../sibling/file", "cd .. && rm -rf other", "cd /Users/me && touch x",
                    "mkdir /Users/me/newdir", "tee /usr/local/x", "sed -i '' s/a/b/ ~/.zshrc",
                    "git -C ../other commit -m x", "curl -o ~/x.sh https://x"]:
            with self.subTest(cmd=cmd):
                self.assertIn("outside", guards(cmd), cmd)
        for cmd in ["touch src/new.py", "echo hi > notes.txt", "cp ~/Downloads/data.csv .",
                    "mkdir -p build/out", "echo x > /tmp/scratch.txt", "ls /usr/local",
                    "cat ~/.zshrc", "cp a.txt b.txt", "mv a b", "git -C ../other status",
                    "cd src && touch x.py", f"touch {WS}/inside.txt"]:
            with self.subTest(cmd=cmd):
                self.assertNotIn("outside", guards(cmd), cmd)


class Decide(unittest.TestCase):
    def d(self, cmd, mode="ask", allowed=(), **cfg):
        c = dict(CFG, **cfg)
        return decide("run_command", {"command": cmd}, mode, c, allowed, WS)

    def test_tools(self):
        self.assertEqual(decide("read_file", {}, "ask", CFG, [], WS)["decision"], "allow")
        self.assertEqual(decide("edit_file", {}, "ask", CFG, [], WS)["decision"], "ask")
        self.assertEqual(decide("edit_file", {}, "edits", CFG, [], WS)["decision"], "allow")
        self.assertEqual(decide("write_file", {}, "ask", CFG, ["edits"], WS)["decision"], "allow")
        self.assertEqual(decide("write_file", {}, "ask", CFG, ["write_file"], WS)["decision"], "allow")

    def test_modes(self):
        self.assertEqual(self.d("pytest")["decision"], "ask")
        self.assertEqual(self.d("pytest", mode="edits")["decision"], "ask")
        self.assertEqual(self.d("pytest", mode="all")["decision"], "allow")
        self.assertEqual(self.d("git status")["decision"], "allow")
        self.assertEqual(self.d("git status", auto_allow_readonly=False)["decision"], "ask")

    def test_guards_beat_full_auto(self):
        r = self.d("rm -rf build", mode="all")
        self.assertEqual(r["decision"], "ask")
        self.assertEqual(r["reasons"], ["Deletes files"])
        self.assertIsNone(r["allow_key"])
        self.assertEqual(self.d("rm -rf build", mode="all", always_ask=[])["decision"], "allow")
        self.assertEqual(self.d("git push", mode="all")["decision"], "ask")
        self.assertEqual(self.d("pip install x", mode="all")["decision"], "allow")
        self.assertEqual(self.d("pip install x", mode="all", always_ask=["install"])["decision"], "ask")

    def test_always_allow_keys(self):
        self.assertEqual(self.d("npm test -- --watch=false")["allow_key"], "cmd:npm test")
        self.assertEqual(self.d("python3 -m pytest -x")["allow_key"], "cmd:python3 -m pytest")
        self.assertEqual(self.d("pytest -x | tail -20")["allow_key"], "cmd:pytest")
        self.assertEqual(self.d("uv run pytest tests/")["allow_key"], "cmd:uv run pytest")
        self.assertIsNone(self.d("pytest && npm test")["allow_key"])

    def test_allowed_prefixes(self):
        self.assertEqual(self.d("npm test", allowed=["cmd:npm test"])["decision"], "allow")
        self.assertEqual(self.d("npm test -- x | tail -5", allowed=["cmd:npm test"])["decision"], "allow")
        self.assertEqual(self.d("npm test && npm publish", allowed=["cmd:npm test"])["decision"], "ask")
        self.assertEqual(self.d("npm test; rm -rf x", allowed=["cmd:npm test"])["decision"], "ask")
        self.assertEqual(self.d("npm testing", allowed=["cmd:npm test"])["decision"], "ask")
        self.assertEqual(self.d("pytest -q", allowed_commands=["pytest"])["decision"], "allow")
        self.assertEqual(self.d("echo $(pytest)", allowed_commands=["echo"])["decision"], "ask")


if __name__ == "__main__":
    unittest.main()
