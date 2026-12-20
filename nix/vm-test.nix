# Automated NixOS VM integration test booting Caddy + macroetym (Streamlit) against a fixture SQLite DB.
{
  pkgs,
  macroetymPkg,
}:
let
  fixtureData = pkgs.runCommand "macroetym-fixture-data" {
    nativeBuildInputs = [ pkgs.sqlite ];
  } ''
    mkdir -p $out/texts
    sqlite3 $out/etymology.sqlite <<'SQL'
      CREATE TABLE words (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        word TEXT NOT NULL,
        lang TEXT NOT NULL,
        UNIQUE(word, lang)
      );
      CREATE TABLE senses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        word_id INTEGER,
        pos TEXT,
        etymology_text TEXT,
        etymology_templates_json TEXT,
        etymology_chain TEXT,
        FOREIGN KEY (word_id) REFERENCES words (id)
      );
      CREATE TABLE glottolog (
        id TEXT PRIMARY KEY,
        name TEXT,
        family TEXT,
        latitude REAL,
        longitude REAL,
        iso639p3code TEXT,
        family_path TEXT,
        first_year INTEGER,
        last_year INTEGER
      );
      CREATE TABLE pycountry_languages (
        alpha_2 TEXT,
        alpha_3 TEXT,
        name TEXT
      );
      INSERT INTO glottolog VALUES
        ('olde1238', 'Old English', 'indo1319', 52.0, 0.0, 'ang', 'indo1319/germ1287/west2793', 450, 1100),
        ('oldf1239', 'Old French', 'indo1319', 48.8, 2.3, 'fro', 'indo1319/ital1284/roma1334', 842, 1400),
        ('lati1261', 'Latin', 'indo1319', 41.9, 12.5, 'lat', 'indo1319/ital1284', -600, 600);
      INSERT INTO pycountry_languages VALUES
        ('en', 'eng', 'English'),
        ('la', 'lat', 'Latin'),
        ('fr', 'fra', 'French');
      INSERT INTO words (id, word, lang) VALUES
        (1, 'ship', 'en'),
        (2, 'palace', 'en');
      INSERT INTO senses (word_id, pos, etymology_text, etymology_templates_json, etymology_chain) VALUES
        (1, 'noun', 'From Old English scip.', '[{"name": "inh", "args": {"1": "en", "2": "ang", "3": "scip"}}]', 'ang'),
        (2, 'noun', 'From Old French palais, from Latin palatium.', '[{"name": "bor", "args": {"1": "en", "2": "fro", "3": "palais"}}, {"name": "der", "args": {"1": "en", "2": "la", "3": "palatium"}}]', 'fro > la');
      CREATE INDEX idx_word_lang ON words (word, lang);
      CREATE INDEX idx_senses_word_id ON senses (word_id);
    SQL
    printf "The ship sailed to the palace.\n" > $out/texts/sample.txt
  '';
in
pkgs.testers.runNixOSTest {
  name = "macroetym-vm-test";

  nodes.server =
    { pkgs, ... }:
    {
      imports = [ ./module.nix ];

      virtualisation.memorySize = 2048;

      environment.systemPackages = [
        macroetymPkg
        pkgs.curl
      ];

      services.macroetym = {
        enable = true;
        package = macroetymPkg;
        bind = "127.0.0.1";
        port = 8501;
        dataDir = fixtureData;
        dbPath = "${fixtureData}/etymology.sqlite";
        textsDir = "${fixtureData}/texts";
      };

      services.caddy = {
        enable = true;
        virtualHosts.":80" = {
          extraConfig = ''
            header {
              TDM-Reservation "1"
              X-Content-Type-Options "nosniff"
              X-Frame-Options "SAMEORIGIN"
            }

            @static_seo {
              path /robots.txt /sitemap.xml
            }
            handle @static_seo {
              root * ${macroetymPkg}/share/macroetym
              file_server
            }

            @probes {
              path *.php /wp-admin* /wp-login*
            }
            handle @probes {
              respond 404
            }

            handle {
              reverse_proxy 127.0.0.1:8501
            }
          '';
        };
      };
    };

  testScript = ''
    server.start()
    server.wait_for_unit("macroetym.service")
    server.wait_for_unit("caddy.service")
    server.wait_for_open_port(8501)
    server.wait_for_open_port(80)

    # 1. Streamlit health endpoint via Caddy
    health = server.succeed("curl -fsS http://127.0.0.1/_stcore/health")
    assert health.strip() == "ok", f"Unexpected health response: {health!r}"

    # 2. Main Streamlit page loads with SAMEORIGIN framing header (for components.html)
    headers = server.succeed("curl -fsS -D - -o /tmp/home.html http://127.0.0.1/")
    assert "x-frame-options: sameorigin" in headers.lower(), headers
    home = server.succeed("cat /tmp/home.html")
    assert "Streamlit" in home or "_stcore" in home, home[:300]

    # 3. robots.txt and sitemap.xml are served cleanly by Caddy
    robots = server.succeed("curl -fsS http://127.0.0.1/robots.txt")
    assert "User-agent: *" in robots and "Sitemap: https://macro-etym.org/sitemap.xml" in robots, robots
    sitemap = server.succeed("curl -fsS http://127.0.0.1/sitemap.xml")
    assert "https://macro-etym.org/about" in sitemap and "https://macro-etym.org/examples" in sitemap, sitemap

    # 4. Scanner probes return 404 immediately
    code = server.succeed("curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/wp-admin.php")
    assert code.strip() == "404", code

    # 5. Packaged CLI works offline with bundled SpaCy model against fixture DB
    out = server.succeed(
        "MACROETYM_DB_PATH=${fixtureData}/etymology.sqlite "
        "MACROETYM_AUTO_DOWNLOAD_SPACY=0 "
        "macroetym ${fixtureData}/texts/sample.txt --lang eng"
    )
    assert "Germanic" in out, out
    assert "Latinate" in out, out
  '';
}
