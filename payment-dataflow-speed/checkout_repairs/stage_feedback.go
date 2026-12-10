package agent

import (
 "encoding/json"
 "fmt"
 "checkoutservice-agent/ollama"
)

// Supplies guidance, never a fabricated call or service result.
func debugNextHint(successful map[string]bool, definitions []ollama.ToolDefinition,user string)string{
 for _,name:=range []string{"get_cart","get_product","quote_shipping","charge_card","ship_order","send_order_confirmation","empty_cart"}{
  if successful[name]{continue}
  required:=[]byte("[]")
  for _,definition:=range definitions{if definition.Function.Name==name{required,_=json.Marshal(definition.Function.Parameters["required"])}}
  hint:=fmt.Sprintf("Next missing operation: %s. Required argument names: %s. Use the original request and actual tool results. Return one tool request only, then wait. Do not repeat successful payment or shipment. Do not return a final order yet.",name,required)
  if name=="get_cart" || name=="empty_cart"{hint+=fmt.Sprintf(" Set user_id to %q.",user)}
  if name=="get_product"{hint+=" Retrieve every cart product not yet looked up before moving on."}
  return hint
 }
 return "All required operation names have succeeded. Return the final order using actual tool results."
}
