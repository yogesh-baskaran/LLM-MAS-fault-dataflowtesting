package tools

import (
 "encoding/json"
 "strings"
 "strconv"
 "fmt"
 "io"
)

// Numeric fields are declared by the checkout tool schemas and nested structs.
// Never infer types from a value's contents (addresses/identifiers are strings).
func normalizeJSON(input string) (string,error) {
 decoder:=json.NewDecoder(strings.NewReader(input));decoder.UseNumber()
 var raw any
 if err:=decoder.Decode(&raw);err!=nil{return "",err}
 var trailing any;if decoder.Decode(&trailing)!=io.EOF{return "",fmt.Errorf("debug checkout: trailing argument content")}
 normalized,err:=normalizeDebugArgument("",raw);if err!=nil{return "",err}
 output,err:=json.Marshal(normalized);return string(output),err
}

func normalizeDebugArgument(key string,value any)(any,error){
 numeric:=map[string]bool{"units":true,"nanos":true,"quantity":true,"zip_code":true,
  "amount_units":true,"amount_nanos":true,"card_expiry_year":true,"card_expiry_month":true,
  "card_cvv":true,"shipping_cost_units":true,"shipping_cost_nanos":true}
 if text,ok:=value.(string);ok {
  if numeric[key] {number,err:=strconv.ParseInt(text,10,64);if err!=nil{return nil,fmt.Errorf("debug checkout: invalid integer field %s",key)};return number,nil}
  if key=="items" || key=="item" || key=="cost" {
   var parsed any;decoder:=json.NewDecoder(strings.NewReader(text));decoder.UseNumber()
   if err:=decoder.Decode(&parsed);err!=nil{return nil,fmt.Errorf("debug checkout: invalid structured field %s",key)}
   return normalizeDebugArgument(key,parsed)
  }
  return text,nil
 }
 switch typed:=value.(type){
 case map[string]any:
  for field,child:=range typed {next,err:=normalizeDebugArgument(field,child);if err!=nil{return nil,err};typed[field]=next};return typed,nil
 case []any:
  for index,child:=range typed {next,err:=normalizeDebugArgument("",child);if err!=nil{return nil,err};typed[index]=next};return typed,nil
 default:return value,nil
 }
}
