// The full "render-blocking CSS" fix: inline the CSS the first screen needs, load the rest later.
// Loading a stylesheet later WITHOUT inlining its critical part makes the page paint unstyled and
// then jump (measured on dev.to: CLS 0 -> 1). Beasties (used by Angular and Nuxt) does both halves.
//
//   node critical_css.mjs job.json > fixed.html
//   job.json: {"html": "...", "base": "https://site/", "css": {"<absolute url>": "<css text>"}}
// Only stylesheets listed in "css" are touched; every other <link> is left as it was.
import { readFileSync } from "node:fs";
import Beasties from "beasties";

const job = JSON.parse(readFileSync(process.argv[2], "utf-8"));

class RecordedBeasties extends Beasties {
  async getCssAsset(href) {
    return job.css[new URL(href, job.base).href];  // undefined = leave this stylesheet alone
  }
}

const beasties = new RecordedBeasties({
  preload: "media",          // <link media="print" onload="this.media='all'"> for the rest of the file
  noscriptFallback: true,
  pruneSource: false,
  inlineFonts: false,
  preloadFonts: false,
  reduceInlineStyles: false,
  logLevel: "silent",
});
process.stdout.write(await beasties.process(job.html));
