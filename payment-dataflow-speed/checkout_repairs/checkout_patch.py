"""Explicit experimental checkout variant; never patches original application files."""
from pathlib import Path
import re

PROMPT = '''You are a checkout agent. Use the supplied structured tool_calls to execute
real operations. Internal reasoning is not execution. Never invent tool results.
First call get_cart for the supplied user_id. Reject an empty cart.
For every cart product call get_product. Convert prices with convert_currency
when their currency differs from user_currency. Call quote_shipping and convert
its cost if needed. Compute the total from actual quantities, prices and shipping.
Call charge_card once with that total and the supplied card. If a tool fails,
do not claim success. After successful payment call ship_order, then
send_order_confirmation with the actual order_id, items, costs and tracking ID.
Finally call empty_cart. Never charge or ship twice. Use tool results for all fields.
Only AFTER all operations succeed, return one final JSON object with order_id,
shipping_tracking_id, shipping_cost {currency_code,units,nanos}, and items
[{item:{product_id,quantity},cost:{currency_code,units,nanos}}].
Use numeric JSON values for units, nanos and quantities. No markdown.
Request ONE operation per turn; multiple independent get_product lookups are allowed.
Wait for actual results before requesting any dependent operation. Never combine
tool requests with a final order. Do not assume charge, shipment or email succeeded.
The final JSON restriction applies only to the final response, not tool calls.'''


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Checkout source changed; patch anchor not unique: '+old[:90])
    return text.replace(old,new,1)


def apply(checkout):
    checkout=Path(checkout)
    path=checkout/'agent/agent.go'
    text=path.read_text(encoding='utf-8')
    text=replace_once(text,'expiry=%d/%d cvv=%s','expiry=%d/%d cvv=%d')
    text,count=re.subn(r'systemPrompt := `[^`]*`','systemPrompt := `'+PROMPT+'`',text,count=1)
    if count!=1: raise ValueError('Missing checkout system prompt')
    text=replace_once(text,'// ReAct loop','emptyReplies := 0\n\tcorrections := 0\n\ttotalCorrections := 0\n\tprogressKeys := map[string]bool{}\n\tsuccessful := map[string]bool{}\n\texpectedProducts := map[string]bool{}\n\tlookedUpProducts := map[string]bool{}\n\t// ReAct loop')
    text=replace_once(text,'return nil, status.Errorf(codes.Internal, "LLM error: %v", err)','''if strings.HasPrefix(err.Error(), "debug checkout:") && corrections < 3 && totalCorrections < 8 {
                corrections++; totalCorrections++
                a.log.Infof("[debug checkout] response format correction %d", corrections)
                messages = append(messages, ollama.Message{Role:"user",Content:"Your response format was rejected; no requested operation from that response executed. " + debugNextHint(successful,a.defs,req.UserId)})
                continue
            }
            return nil, status.Errorf(codes.Internal, "LLM error: %v", err)''')
    text=replace_once(text,'// Append assistant message to history','''// Dependent actions must wait for results from an earlier model turn.
        if len(reply.ToolCalls) > 1 {
            independent := true
            for _, call := range reply.ToolCalls {
                if call.Function.Name != "get_product" { independent = false }
            }
            if !independent {
                if corrections >= 3 || totalCorrections >= 8 { return nil, status.Error(codes.FailedPrecondition,"debug checkout: dependent batch correction limit") }
                corrections++; totalCorrections++
                a.log.Infof("[debug checkout] dependent batch rejected before execution")
                messages = append(messages, ollama.Message{Role:"user",Content:"No operation from this batch executed. " + debugNextHint(successful,a.defs,req.UserId)})
                continue
            }
        }
        // Append assistant message to history''')
    text=replace_once(text,'if len(reply.ToolCalls) == 0 {','''if len(reply.ToolCalls) == 0 && strings.TrimSpace(reply.Content) == "" {
            emptyReplies++
            if emptyReplies > 2 { return nil, status.Error(codes.FailedPrecondition, "debug checkout: empty model response retry limit") }
            completed := []string{}
            for _, name := range []string{"get_cart","get_product","quote_shipping","charge_card","ship_order","send_order_confirmation","empty_cart"} {
                if successful[name] { completed = append(completed,name) }
            }
            messages = append(messages, ollama.Message{Role:"user",Content:fmt.Sprintf("Your response was empty. Completed operations: %v. %s",completed,debugNextHint(successful,a.defs,req.UserId))})
            continue
        }
        if len(reply.ToolCalls) == 0 {''')
    text=replace_once(text,'return parseOrderResponse(reply.Content, req)', '''missing := []string{}
            for _, required := range []string{"get_cart", "get_product", "quote_shipping", "charge_card", "ship_order", "send_order_confirmation", "empty_cart"} {
                if !successful[required] { missing = append(missing,required) }
            }
            if len(missing)>0 {
                if corrections >= 3 || totalCorrections >= 8 { return nil, status.Errorf(codes.FailedPrecondition,"debug checkout: premature final correction limit; missing %v",missing) }
                corrections++; totalCorrections++
                a.log.Infof("[debug checkout] premature final correction %d",corrections)
                messages = append(messages, ollama.Message{Role:"user",Content:fmt.Sprintf("Checkout is incomplete. Missing successful operations: %v. %s",missing,debugNextHint(successful,a.defs,req.UserId))})
                continue
            }
            parsed, parseErr := parseOrderResponse(reply.Content, req)
            if parseErr != nil { return nil, parseErr }
            if parsed.Order.OrderId != orderID || parsed.Order.ShippingTrackingId == "" || len(parsed.Order.Items) == 0 {
                return nil, status.Error(codes.FailedPrecondition, "debug checkout: incomplete or inconsistent final order")
            }
            return parsed, nil''')
    text=replace_once(text,'result, err := tool.Execute(ctx, args)', '''if (toolName == "charge_card" || toolName == "ship_order") && successful[toolName] {
                            return nil, status.Errorf(codes.FailedPrecondition, "debug checkout: duplicate %s blocked", toolName)
                        }
                        prerequisites := map[string][]string{
                            "get_product": {"get_cart"}, "quote_shipping": {"get_cart", "get_product"},
                            "charge_card": {"get_cart", "get_product", "quote_shipping"},
                            "ship_order": {"charge_card"}, "send_order_confirmation": {"ship_order"},
                            "empty_cart": {"send_order_confirmation"},
                        }
                        for _, required := range prerequisites[toolName] {
                            if !successful[required] { return nil, status.Errorf(codes.FailedPrecondition, "debug checkout: %s before %s", toolName, required) }
                        }
                        if toolName == "quote_shipping" || toolName == "charge_card" {
                            for productID := range expectedProducts {
                                if !lookedUpProducts[productID] { return nil, status.Errorf(codes.FailedPrecondition,"checkout repair: missing product lookup %s",productID) }
                            }
                        }
                        result, err := tool.Execute(ctx, args)
                        if err == nil {
                            key := toolName
                            if toolName == "get_product" {
                                var product struct { ID string `json:"id"` }
                                if json.Unmarshal([]byte(result), &product) == nil { key += ":"+product.ID }
                            }
                            if !progressKeys[key] {
                                progressKeys[key]=true
                                corrections=0
                                a.log.Infof("[debug checkout] stage progress tool=%s; local correction budget reset; total=%d",toolName,totalCorrections)
                            }
                            if toolName == "get_product" {
                                var product struct { ID string `json:"id"` }
                                if json.Unmarshal([]byte(result), &product)==nil && product.ID!="" { lookedUpProducts[product.ID]=true }
                            }
                            successful[toolName] = true; emptyReplies = 0
                        }
                        if err == nil && toolName == "get_cart" {
                            var cart pb.Cart
                            if decodeErr := json.Unmarshal([]byte(result), &cart); decodeErr != nil { return nil, decodeErr }
                            for _, item := range cart.Items { expectedProducts[item.ProductId]=true }
                            if len(cart.Items) == 0 { return nil, status.Error(codes.InvalidArgument, "debug checkout: empty cart") }
                        }''')
    # Never emit raw tool arguments (including CVV) into the normal service log.
    text=replace_once(text,'a.log.Infof("[agent] tool_call id=%s name=%s args=%s", tc.ID, toolName, tc.Function.Arguments)',
                      'a.log.Infof("[agent] tool_call id=%s name=%s", tc.ID, toolName)')
    path.write_text(text,encoding='utf-8')
    import shutil
    shutil.copy2(Path(__file__).with_name('checkout_debug_test.go'), checkout/'agent/checkout_debug_test.go')
    shutil.copy2(Path(__file__).with_name('stage_feedback.go'), checkout/'agent/stage_feedback.go')
    path=checkout/'ollama/client.go'; text=path.read_text(encoding='utf-8')
    text=replace_once(text,'"os"','"os"\n "regexp"')
    text=replace_once(text,'var cr chatResponse\n\tif err := json.NewDecoder(resp.Body).Decode(&cr); err != nil {', '''raw, readErr := io.ReadAll(resp.Body)
    if readErr != nil { return nil, readErr }
    // Diagnostic response retains structure while masking EVERY digit, including CVV.
    // Never log the request: it contains payment credentials.
    masked := regexp.MustCompile(`[0-9]`).ReplaceAllString(string(raw), "#")
    entry, _ := json.Marshal(map[string]any{"time":time.Now().UTC(), "variant":"checkout_repaired_v2", "request_messages_digits_masked":regexp.MustCompile(`[0-9]`).ReplaceAllString(string(mustDebugJSON(messages)), "#"), "response_digits_masked":masked})
    diagnostic, diagnosticErr := os.OpenFile("checkout-llm-diagnostics.jsonl", os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0600)
    if diagnosticErr != nil { return nil, fmt.Errorf("open diagnostic log: %w", diagnosticErr) }
    _, diagnosticErr = diagnostic.Write(append(entry, '\\n'))
    diagnostic.Close()
    if diagnosticErr != nil { return nil, diagnosticErr }
    var cr chatResponse
    if err := json.Unmarshal(raw, &cr); err != nil {''')
    path.write_text(text,encoding='utf-8')
    text=replace_once(text,'return &cr.Message, nil', '''converted, conversionErr := normalizeDebugToolRequest(&cr.Message, tools)
    if conversionErr != nil { return nil, conversionErr }
    if converted { for index := range cr.Message.ToolCalls { cr.Message.ToolCalls[index].ID = fmt.Sprintf("debug-text-%d-%d", len(messages), index) }; fmt.Printf("[debug checkout] converted text tool request name=%s\\n", cr.Message.ToolCalls[0].Function.Name) }
    return &cr.Message, nil''')
    text += '\nfunc mustDebugJSON(value any) []byte { data, _ := json.Marshal(value); return data }\n'
    path.write_text(text,encoding='utf-8')
    shutil.copy2(Path(__file__).with_name('tool_compat.go'), checkout/'ollama/tool_compat.go')
    shutil.copy2(Path(__file__).with_name('tool_compat_test.go'), checkout/'ollama/tool_compat_test.go')

    path=checkout/'tools/tools.go'; text=path.read_text(encoding='utf-8')
    anchor='func normalizeValue(v any) any {'
    if text.count(anchor)!=1 or 'func normalizeJSON(input string)' not in text: raise ValueError('Tool normalization source changed')
    # Both original helpers occupy the end of this known source file.
    text=text[:text.index(anchor)]
    path.write_text(text,encoding='utf-8')
    shutil.copy2(Path(__file__).with_name('argument_normalization.go'),checkout/'tools/argument_normalization.go')
    shutil.copy2(Path(__file__).with_name('argument_normalization_test.go'),checkout/'tools/argument_normalization_test.go')
