# ff7pack

ff7pack.py builds a SoundFont 2 pack that replaces the SPU samples of the PlayStation version of Final Fantasy VII. It takes the replacement sounds from the SoundFonts of the 1998 PC release, which you need to own: FF7.sf2 and lb2.SF2 from the data/midi folder of its install. The later releases, GOG and Steam included, do not carry them. Both files are checked by MD5 and anything else is refused.

Run `python3 ff7pack.py --sf2-dir <folder with FF7.sf2 and lb2.SF2> [--awe-rom awe32.raw] -o out.sf2`. Each row of mapping.tsv names a PlayStation sample by its signature and the preset and key that stand in for it. The optional last column, gain_db, scales that row's sample by the given number of decibels, to match the original's level in the game; an empty or missing value means 0 dB. The pack format carries no level of its own, so the gain is applied to the sample points. A gain that would clip a sample stops the build, naming the row and the most that sample takes. Two rows use samples stored in the ROM of the EMU8000 sound chip and are skipped without a dump of it. excluded.tsv lists the samples left as they are, with the reason for each.

The pack format is described in https://github.com/ps1dev/standards/blob/main/SPUSAMPLE.md, and PCSX-Redux loads packs from its SPU Samples window.
