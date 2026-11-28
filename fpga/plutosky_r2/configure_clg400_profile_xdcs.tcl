# Install the profile's primary clock before generated ADI clock constraints,
# followed by supplemental radio I/O timing after PS clocks are available.
# This helper only edits the disposable Vivado project passed by the caller.
proc frs_configure_clg400_profile_xdcs {project_dir script_dir timing_xdc} {
  set project_dir [file normalize $project_dir]
  set script_dir [file normalize $script_dir]
  set work_root [file normalize [file join $script_dir ../.. work]]
  if {![string match "${work_root}/*" $project_dir]} {
    error "Refusing to configure profile XDCs outside a disposable work project: $project_dir"
  }
  set early_xdc [file join $script_dir clg400_rx_clock_early.xdc]
  if {[info exists ::env(FRS_EARLY_CLOCK_XDC)] && $::env(FRS_EARLY_CLOCK_XDC) ne ""} {
    set early_xdc [file normalize $::env(FRS_EARLY_CLOCK_XDC)]
  }
  if {$timing_xdc eq ""} {
    set timing_xdc [file join $script_dir clg400_ad936x_provisional_io_timing.xdc]
  }
  set timing_xdc [file normalize $timing_xdc]
  if {![file isfile $early_xdc]} { error "Missing CLG400 early clock XDC: $early_xdc" }
  if {![file isfile $timing_xdc]} { error "Missing CLG400 profile timing XDC: $timing_xdc" }

  foreach {xdc order} [list $early_xdc EARLY $timing_xdc LATE] {
    set basenames [list [file tail $xdc]]
    if {$order eq "LATE"} {
      # Even when FRS_TIMING_XDC selects a diagnostic variant, remove the
      # default profile XDC from the disposable source-project copy.
      lappend basenames clg400_ad936x_provisional_io_timing.xdc
    }
    set stale [list]
    foreach basename [lsort -unique $basenames] {
      set filter [format {NAME =~ "*%s"} $basename]
      set matches [get_files -all -quiet -filter $filter]
      foreach candidate $matches {
        if {[lsearch -exact $stale $candidate] < 0} {
          lappend stale $candidate
        }
      }
    }
    # remove_files only removes these owned XDC references from this open
    # disposable project; it does not delete or modify the source files.
    if {[llength $stale]} { remove_files $stale }

    add_files -fileset constrs_1 -norecurse $xdc
    set installed [get_files -all -quiet $xdc]
    if {[llength $installed] != 1} {
      error "Expected exactly one installed profile XDC $xdc; found $installed"
    }
    set_property IS_ENABLED true $installed
    set_property USED_IN_SYNTHESIS false $installed
    set_property USED_IN_IMPLEMENTATION true $installed
    set_property PROCESSING_ORDER $order $installed
    puts "FRS_PROFILE_XDC=$order:$xdc"
  }
}
