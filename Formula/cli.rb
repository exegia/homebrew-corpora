# corpora — command-line and terminal UI for corpora-core, hosted in this
# repo (src/corpora_cli).
#
# The formula installs the corpora-cli package into its own virtualenv with
# pip resolving its few Python dependencies (typer, rich, corpora-linking)
# from PyPI, rather than vendoring each as a Homebrew resource stanza: this
# is a personal tap.
#
# The corpora-core tools the commands run (the converters, corpora-validate)
# are separate and are not installed by this formula; neither are the
# optional NSH (`corpora tui`) and Rex (`corpora rex`) tools.
#
# `url` points at this repo's own release-tag tarball; the tag's VERSION
# file is the package version (hatch reads it), so the tarball builds the
# exact released wheel (version is inferred from the tag URL — an explicit
# stanza fails `brew audit` as redundant). The bump workflow
# (.github/workflows/bump.yml) rewrites url/sha256 on each corpora-cli
# release tag.
class Cli < Formula
  include Language::Python::Virtualenv

  desc "Command-line and terminal UI for the corpora-core corpus tools"
  homepage "https://github.com/exegia/homebrew-corpora"
  url "https://github.com/exegia/homebrew-corpora/archive/refs/tags/v2.3.0.tar.gz"
  sha256 "e4e11114538531c1bb981b344f5fb47ea20fc1af518102c4dc3573200f21fb4a"
  license "MIT"

  depends_on "python@3.13"

  def install
    virtualenv_create(libexec, "python3.13")
    # Resolve the dependencies from PyPI; buildpath is the corpora-cli source
    # tree itself.
    system libexec/"bin/python", "-m", "pip", "install", buildpath.to_s
    # Releases up to 2.3.x depend on corpora-py, and this formula builds
    # whichever release `url` names, so the three fix-ups those releases need
    # stay until the pinned release no longer has that dependency. On a
    # release without corpora-py each of them does nothing.
    #  1. corpora-py < 2.3.0 also declares a `corpora` entry point; reinstall
    #     corpora-cli on top so its script deterministically wins.
    system libexec/"bin/python", "-m", "pip", "install",
           "--force-reinstall", "--no-deps", buildpath.to_s
    #  2. Homebrew's linkage fixer hard-fails on watchfiles' Rust dylib
    #     ("Failed changing dylib ID"), so the serving extras must be gone
    #     before Homebrew post-processes the keg.
    system libexec/"bin/python", "-m", "pip", "uninstall", "-y",
           "uvloop", "watchfiles", "jedi", "parso"
    bin.install_symlink libexec/"bin/corpora"
    #  3. `corpora-api` and `cf-mcp` are corpora-py's entry points: link them
    #     only where the release still installs them.
    %w[corpora-api cf-mcp].each do |name|
      bin.install_symlink libexec/"bin"/name if (libexec/"bin"/name).exist?
    end
  end

  # Homebrew's post-install processing leaves many of the pip-installed
  # native extensions (pydantic-core, ...) with invalid ad-hoc
  # code signatures; on Apple Silicon the kernel then SIGKILLs the process
  # with "Code Signature Invalid" the moment such a page is executed. Re-sign
  # every Mach-O in the virtualenv after everything else has touched it —
  # post_install_steps runs last (and on `brew postinstall corpora` for an
  # already-broken keg).
  # codesign is macOS-only; Linuxbrew has no codesign and no signature
  # enforcement, so skip re-signing there.
  post_install_steps do
    on_macos do
      run "/usr/bin/find",
          args: ["{{libexec}}/lib", "-type", "f", "(", "-name", "*.so", "-o", "-name", "*.dylib", ")",
                 "-exec", "/usr/bin/codesign", "--force", "--sign", "-", "{}", ";"]
    end
  end

  test do
    # The corpora-core tools the commands run are not installed by this
    # formula, so the test checks the command surface and the one feature
    # that needs nothing else: reference retrieval.
    assert_match "convert", shell_output("#{bin}/corpora --help")

    (testpath/"snapshot.json").write <<~JSON
      {"endpoint":{
        "work_id":"fixture","edition_id":"e","package_id":"p","revision":"r1","document_id":"d"
      },"stream_id":"body","text":"Before. Linked words. After."}
    JSON
    (testpath/"endpoint.json").write <<~JSON
      {"work_id":"fixture","edition_id":"e","package_id":"p","revision":"r1","document_id":"d",
        "locators":[{"kind":"text","stream_id":"body","start":8,"end":20,
          "exact":"Linked words","prefix":"Before. ","suffix":". After."}]}
    JSON
    assert_match "Linked words",
                 shell_output("#{bin}/corpora references retrieve endpoint.json --snapshot snapshot.json")
    (testpath/"stale.json").write (testpath/"endpoint.json").read.sub('"revision":"r1"', '"revision":"r2"')
    assert_match "Selection is stale",
                 shell_output("#{bin}/corpora references retrieve stale.json --snapshot snapshot.json 2>&1", 1)
  end
end
