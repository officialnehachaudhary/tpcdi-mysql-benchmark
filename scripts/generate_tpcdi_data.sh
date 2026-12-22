#!/usr/bin/env bash
# Generate TPC-DI source data with DIGen.
#
# Usage: scripts/generate_tpcdi_data.sh <scale_factor> [jvm_options]
#   scale_factor  integer >= 3
#   jvm_options   passed to the PDGF JVM, e.g. "-Xmx4g" (DIGen default: -Xmx1g)
#
# Output: data/tpcdi/sf<scale_factor>/ (Batch1..3, *_audit.csv, digen_report.txt)
# Do not edit digen_report.txt: its row counts are needed for the metric.
set -euo pipefail

usage() {
  echo "usage: $0 <scale_factor (>= 3)> [jvm_options, e.g. \"-Xmx4g\"]" >&2
  exit 2
}

if [[ $# -lt 1 || $# -gt 2 ]]; then usage; fi
sf=$1
jvm_opts=${2:-}
if ! [[ $sf =~ ^[0-9]+$ ]] || (( sf < 3 )); then usage; fi

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
digen_dir=$repo_root/tools/DIGen
out_dir=$repo_root/data/tpcdi/sf$sf

if [[ ! -f $digen_dir/DIGen.jar || ! -d $digen_dir/PDGF ]]; then
  echo "DIGen not found in $digen_dir (see setup.md)" >&2
  exit 1
fi

# DIGen/PDGF (2015) is meant for Java 8. Prefer a Java 8 JDK if one is installed.
if [[ -z ${JAVA_HOME:-} && -x /usr/libexec/java_home ]]; then
  if jdk8_home=$(/usr/libexec/java_home -v 1.8 2>/dev/null); then JAVA_HOME=$jdk8_home; fi
fi
java_bin=java
if [[ -n ${JAVA_HOME:-} ]]; then java_bin=$JAVA_HOME/bin/java; fi
if ! java_version=$("$java_bin" -version 2>&1 | head -n 1) || [[ -z $java_version ]]; then
  echo "Java not found; install Java 8 (see setup.md)" >&2
  exit 1
fi
if [[ $java_version != *'"1.8.'* ]]; then
  echo "warning: DIGen is meant for Java 8, using: $java_version" >&2
fi

if [[ -d $out_dir && -n $(ls -A "$out_dir") ]]; then
  echo "$out_dir is not empty; delete it first to regenerate SF $sf" >&2
  exit 1
fi
mkdir -p "$out_dir"

args=(-sf "$sf" -o "$out_dir")
if [[ -n $jvm_opts ]]; then args+=(-jvm "$jvm_opts"); fi

# DIGen finds PDGF relative to the working directory and expects a lowercase
# pdgf directory on case-sensitive filesystems. Stage its inputs outside the
# read-only toolkit so the vendor files remain unchanged.
work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT
cp "$digen_dir/DIGen.jar" "$work_dir/DIGen.jar"
cp -R "$digen_dir/PDGF" "$work_dir/PDGF"
ln -s PDGF "$work_dir/pdgf"
cd "$work_dir"
echo "Generating TPC-DI SF $sf into $out_dir with $java_version"
echo "DIGen displays its license notice before generation."
start=$(date +%s)
"$java_bin" -jar DIGen.jar "${args[@]}"

# DIGen only writes the report when PDGF exits successfully.
if [[ ! -f $out_dir/digen_report.txt ]]; then
  echo "DIGen did not finish successfully (no digen_report.txt in $out_dir)" >&2
  exit 1
fi
echo "Finished in $(( $(date +%s) - start ))s: $out_dir"
