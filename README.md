[![Gitpod ready-to-code](https://img.shields.io/badge/Gitpod-ready--to--code-blue?logo=gitpod)](https://gitpod.io/#https://github.com/JonathanReeve/macro-etym)

# The Macro-Etymological Analyzer

Have you ever wanted to know what proportion of your text is words of Latinate or Germanic origin? 

This is a tool for macro-etymological text analysis. It looks up all the words in your text in an etymological dictionary (the [Etymological Wordnet](http://etym.org/)), and compiles statistics about them. 

This tool provides both a command-line interface and a web interface.

## Changelog

See [CHANGELOG.md](CHANGELOG.md) for a detailed history of changes.

## Installation and Usage

### For Users

The easiest way to install `macroetym` is with `pip` or `uv`.

```bash
# With pip
pip install .
# With uv
uv pip install .
```

#### Command-Line Interface

To compute the macro-etymology of a text, just give the filename of a text in your current working directory: 
 
    macroetym analyze moby-dick.text

                   moby-dick.txt
    Austronesian   0.050381
    Balto-Slavic   0.028789
    Celtic         0.115158
    Germanic      35.710858
    Hellenic       0.964445
    Indo-Iranian   0.127153
    Japonic        0.019193
    Latinate      62.415431
    Other          0.237513
    Semitic        0.230315
    Turkic         0.071974
    Uralic         0.028789

To compare the macro-etymologies of two or more texts, supply them as arguments: 

    macroetym analyze moby-dick.txt pride-and-prejudice.txt

To see that data represented in a chart (experimental), try appending `--chart`. 
Although you might be better off outputting it as a CSV (with `--csv`) and then making your own chart using spreadsheet software. 

To see a full list of options, run:

    macroetym analyze --help

That should show you this screen: 

```
Usage: macroetym [OPTIONS] FILENAMES...

  Analyzes a text(s) for the etymologies of its words, and tallies the
  words by origin language, and origin language family.

Options:
  --allstats           Get all etymological statistics about the file(s).
  --lang TEXT          Specify the language of the texts. Use ISO639-3 three-
                       letter language code, or 'auto' for automatic detection.
                       Default is 'auto'.
  --showfamilies TEXT  A comma-separated list of language families to show,
                       e.g. Latinate,Germanic
  --affixes            Don't ignore affixes. Default is to ignore them.
  --current            Don't ignore current language and its middle variants.
                       Default is to ignore them.
  -c, --csv            Print a machine-readable CSV instead of a pretty
                       table.
  --chart              Make a pretty graph of the results. For one text, a
                       pie; for multiple, a bar.
  --verbose            Show debugging messages.
  --help               Show this message and exit.
```

#### Web Interface

This package also comes with a web interface. To use it, run: 

    macroetym web

This will open a web page in your browser. You can use the interface to upload a text file or choose from pre-loaded texts and see the etymological analysis and an annotated version of the text.

### For Developers (Hacking)

This project uses the [Nix package manager](https://nixos.org/) with Flakes to provide a reproducible development environment.

1.  **Clone the repository:**
    ```bash
    git clone https://github.com/JonathanReeve/macro-etym
    cd macro-etym
    ```

2.  **Activate the development environment:**
    If you have `nix` and `direnv` installed, the environment should activate automatically when you enter the directory.

    Otherwise, you can activate it manually:
    ```bash
    nix develop
    ```
    This will download all necessary dependencies, including the correct version of Python and any required system libraries. The first time you enter the environment, it will also set up a local virtual environment using `uv` and download the necessary SpaCy models. You will then be in a shell with `macroetym` available as a command.
