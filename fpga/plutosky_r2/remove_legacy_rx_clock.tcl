# Replace only the inherited 250 MHz RX input clock line in a disposable
# CLG400 project copy. The dedicated profile clock-only EARLY XDC supplies the
# correct 6.4 MS/s (39.063 ns) clock. Keep all package-pin and other board
# constraints unchanged.
proc frs_remove_legacy_rx_clock {project_dir} {
  set project_dir [file normalize $project_dir]
  set files [get_files -all -quiet -filter {NAME =~ "*projects/fmcomms2/zc702/system_constr.xdc"}]
  if {[llength $files] != 1} {
    error "Expected exactly one CLG400 board XDC before RX-clock cleanup; found $files"
  }
  set path [file normalize [get_property NAME [lindex $files 0]]]
  if {![string match "${project_dir}/*" $path] || ![file isfile $path]} {
    error "Refusing to edit a board XDC outside the disposable project copy: $path"
  }
  set fd [open $path r]
  set source [read $fd]
  close $fd

  # Match only the exact inherited constraint and the exact marker this helper
  # writes. Unknown, duplicate, and mixed states require manual review.
  set legacy_pattern {(?m)^create_clock[ \t]+-period[ \t]+4\.000[ \t]+-name[ \t]+rx_clk[ \t]+\[get_ports[ \t]+rx_clk_in_p\][ \t]*\r?$}
  set marker_pattern {(?m)^# FRS CLG400 profile: 39\.063 ns rx_clk is defined by the clock-only EARLY profile XDC\.[ \t]*\r?$}
  set legacy_matches [regexp -all -- $legacy_pattern $source]
  set marker_matches [regexp -all -- $marker_pattern $source]
  if {$legacy_matches == 0 && $marker_matches == 1} {
    puts "FRS_LEGACY_RX_CLOCK_ALREADY_CLEAN=$path"
    return
  }
  if {$legacy_matches != 1 || $marker_matches != 0} {
    error "Expected exactly one legacy 4.000 ns rx_clk line and no cleanup marker, or one marker and no legacy line, in $path; found legacy=$legacy_matches marker=$marker_matches"
  }
  set replacement "# FRS CLG400 profile: 39.063 ns rx_clk is defined by the clock-only EARLY profile XDC."
  set updated [regsub -- $legacy_pattern $source $replacement]
  set tmp "${path}.frs-tmp-[pid]"
  set out [open $tmp w]
  puts -nonewline $out $updated
  close $out
  file rename -force $tmp $path
  puts "FRS_REMOVED_LEGACY_RX_CLOCK_XDC=$path"
}
