if {![info exists ::env(FRS_HOLD_DCP)]} { error "Set FRS_HOLD_DCP." }
open_checkpoint [file normalize $::env(FRS_HOLD_DCP)]
set selected_cells [get_cells -hier -quiet -filter {NAME =~ *adc_data_int_reg* || NAME =~ *adc_pn1_data_d_reg*}]
foreach cell $selected_cells {
  puts "CELL=$cell"
  foreach property {DONT_TOUCH IS_LOC_FIXED IS_BEL_FIXED LOC BEL LOCK_PINS} {
    if {![catch {get_property $property $cell} value]} { puts "  $property=$value" }
  }
  foreach pin [get_pins -quiet -of_objects $cell -filter {REF_PIN_NAME == Q || REF_PIN_NAME == D}] {
    foreach net [get_nets -quiet -of_objects $pin] {
      puts "  PIN=$pin NET=$net"
      foreach property {DONT_TOUCH IS_ROUTE_FIXED FIXED_ROUTE} {
        if {![catch {get_property $property $net} value]} { puts "    $property=$value" }
      }
    }
  }
}
exit
