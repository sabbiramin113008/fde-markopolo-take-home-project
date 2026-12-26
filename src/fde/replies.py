"""Customer replies: fixed templates in English, Bangla and Banglish.

The model never writes a reply. Each outcome code has one template per language and is
filled from facts the code decided (order id, status, amount, policy numbers). That makes
a reply impossible to hallucinate, free to produce, and instant. The cost is less natural
wording, which is the right trade for a first safe version. Free-form answers can be added
later behind the same checks.

Every template says what happens next. None promises a time, because the pack gives no
service level.
"""
from __future__ import annotations

STATUS_WORD = {
    "en": {"placed": "placed", "packed": "packed and getting ready", "shipped": "on its way (shipped)",
           "delivered": "delivered", "cancelled": "cancelled"},
    "bn": {"placed": "অর্ডার নেওয়া হয়েছে", "packed": "প্যাক করা হয়েছে", "shipped": "পাঠানো হয়েছে",
           "delivered": "পৌঁছে গেছে", "cancelled": "বাতিল করা হয়েছে"},
    "banglish": {"placed": "order neya hoyeche", "packed": "pack kora hoyeche", "shipped": "pathano hoyeche (shipped)",
                 "delivered": "deliver hoyeche", "cancelled": "cancel kora hoyeche"},
}
REFUND_STATE_WORD = {
    "en": {"awaiting_approval": "waiting for a team member to approve it", "approved": "approved and being processed",
           "sending": "being processed", "succeeded": "completed",
           "needs_review": "being checked by a team member", "failed": "not processed"},
    "bn": {"awaiting_approval": "একজন টিম সদস্যের অনুমোদনের অপেক্ষায় আছে", "approved": "অনুমোদিত হয়েছে এবং প্রক্রিয়া চলছে",
           "sending": "প্রক্রিয়া চলছে", "succeeded": "সম্পন্ন হয়েছে",
           "needs_review": "একজন টিম সদস্য যাচাই করছেন", "failed": "প্রক্রিয়া করা যায়নি"},
    "banglish": {"awaiting_approval": "ekjon team member er approval er opekkhay ache", "approved": "approve hoyeche, process cholche",
                 "sending": "process cholche", "succeeded": "shesh hoyeche",
                 "needs_review": "ekjon team member check korchen", "failed": "process kora jayni"},
}

T = {
    "status": {
        "en": "Your order {order_id} ({item}) is {status_word}.{extra}",
        "bn": "আপনার অর্ডার {order_id} ({item}): {status_word}।{extra}",
        "banglish": "Apnar order {order_id} ({item}): {status_word}.{extra}"},
    "status_unknown": {
        "en": "I can't confirm the status of order {order_id} right now. I have passed it to a teammate, who will check and reply here.",
        "bn": "অর্ডার {order_id}-এর অবস্থা এখন নিশ্চিত করতে পারছি না। বিষয়টি একজন টিম সদস্যকে দিয়েছি, তিনি দেখে এখানেই জানাবেন।",
        "banglish": "Order {order_id} er obostha ekhon nishchit korte parchi na. Ekjon teammate ke diyechi, uni dekhe ekhanei janaben."},
    "delivery_estimate": {
        "en": " Delivery usually takes {dhaka} days in Dhaka and {outside} days outside Dhaka.",
        "bn": " ঢাকায় সাধারণত {dhaka} দিন এবং ঢাকার বাইরে {outside} দিন লাগে।",
        "banglish": " Dhakay shadharonoto {dhaka} din ar Dhakar baire {outside} din lage."},
    "need_order": {
        "en": "Which order do you mean? Your orders with us: {options}. Please send the order number.",
        "bn": "কোন অর্ডারের কথা বলছেন? আপনার অর্ডার: {options}। অনুগ্রহ করে অর্ডার নম্বরটি পাঠান।",
        "banglish": "Kon order er kotha bolchen? Apnar order gulo: {options}. Order number ta pathan."},
    "no_order": {
        "en": "I couldn't find a matching order for this number. Please check the order number, or ask for a teammate and they will help.",
        "bn": "এই নম্বরে মেলে এমন কোনো অর্ডার খুঁজে পাইনি। অর্ডার নম্বরটি আবার দেখুন, অথবা টিম সদস্যের সাহায্য চান।",
        "banglish": "Ei number e mele emon kono order pai ni. Order number ta abar dekhun, othoba teammate er shahajjo chan."},
    "cancel_done": {
        "en": "Done. Order {order_id} is cancelled.",
        "bn": "হয়ে গেছে। অর্ডার {order_id} বাতিল করা হয়েছে।",
        "banglish": "Hoye geche. Order {order_id} cancel kora hoyeche."},
    "cancel_too_late_shipped": {
        "en": "Order {order_id} has already shipped, so I can't cancel it. You can refuse the delivery, or ask for a return once it arrives. A teammate can help with either.",
        "bn": "অর্ডার {order_id} ইতিমধ্যে পাঠানো হয়ে গেছে, তাই বাতিল করা যাবে না। ডেলিভারি নিতে অস্বীকার করতে পারেন, অথবা পৌঁছানোর পর রিটার্নের অনুরোধ করতে পারেন। দুটোতেই টিম সদস্য সাহায্য করবেন।",
        "banglish": "Order {order_id} already pathano hoye geche, tai cancel kora jabe na. Delivery nite osshikar korte paren, othoba pouchanor por return er onurodh korte paren. Duto te-i teammate shahajjo korben."},
    "cancel_too_late_delivered": {
        "en": "Order {order_id} has already been delivered, so it can't be cancelled. If you want to return it, tell me and I will pass it to a teammate.",
        "bn": "অর্ডার {order_id} ডেলিভারি হয়ে গেছে, তাই বাতিল করা যাবে না। ফেরত দিতে চাইলে জানান, আমি টিম সদস্যকে জানাব।",
        "banglish": "Order {order_id} deliver hoye geche, tai cancel kora jabe na. Ferot dite chaile janan, ami teammate ke janabo."},
    "cancel_already": {
        "en": "Order {order_id} is already cancelled.",
        "bn": "অর্ডার {order_id} আগেই বাতিল করা হয়েছে।",
        "banglish": "Order {order_id} age-i cancel kora hoyeche."},
    "address_done": {
        "en": "Done. The delivery address for order {order_id} is now: {address}",
        "bn": "হয়ে গেছে। অর্ডার {order_id}-এর নতুন ডেলিভারি ঠিকানা: {address}",
        "banglish": "Hoye geche. Order {order_id} er notun delivery thikana: {address}"},
    "address_too_late": {
        "en": "Order {order_id} has already shipped, so the address can't be changed. I have asked a teammate to see if anything can be done.",
        "bn": "অর্ডার {order_id} ইতিমধ্যে পাঠানো হয়েছে, তাই ঠিকানা বদলানো যাবে না। কিছু করা যায় কি না দেখতে একজন টিম সদস্যকে জানিয়েছি।",
        "banglish": "Order {order_id} already pathano hoyeche, tai thikana bodlano jabe na. Kichu kora jay ki na dekhte ekjon teammate ke janiyechi."},
    "address_need": {
        "en": "What is the new delivery address for order {order_id}? Please send the full address.",
        "bn": "অর্ডার {order_id}-এর নতুন ডেলিভারি ঠিকানা কী? পুরো ঠিকানা পাঠান।",
        "banglish": "Order {order_id} er notun delivery thikana ki? Puro thikana pathan."},
    "handover": {
        "en": "I can't decide this one myself, so I have passed it to a teammate with the details. They will reply to you here. Nothing has been changed on your order.",
        "bn": "এটি আমি নিজে সিদ্ধান্ত নিতে পারছি না, তাই বিস্তারিতসহ একজন টিম সদস্যকে দিয়েছি। তিনি এখানেই আপনাকে জানাবেন। আপনার অর্ডারে কিছু বদলানো হয়নি।",
        "banglish": "Eta ami nijey shiddhanto nite parchi na, tai bistarito shoho ekjon teammate ke diyechi. Uni ekhanei janaben. Apnar order e kichu bodlano hoyni."},
    "human_requested": {
        "en": "Of course. I have asked a teammate to take over this conversation, with everything you have told me so far. They will reply here.",
        "bn": "অবশ্যই। এখন পর্যন্ত আপনার সব কথাসহ একজন টিম সদস্যকে কথোপকথনটি নিতে বলেছি। তিনি এখানেই উত্তর দেবেন।",
        "banglish": "Obboshoi. Ekhon porjonto apnar shob kotha shoho ekjon teammate ke conversation ta nite bolechi. Uni ekhanei reply korben."},
    "failsafe": {
        "en": "Sorry, something went wrong on our side. A teammate will follow up with you here. Nothing has been changed on your order.",
        "bn": "দুঃখিত, আমাদের দিকে একটি সমস্যা হয়েছে। একজন টিম সদস্য এখানেই আপনার সাথে যোগাযোগ করবেন। আপনার অর্ডারে কিছু বদলানো হয়নি।",
        "banglish": "Dukkhito, amader dike ekta shomossha hoyeche. Ekjon teammate ekhanei apnar shathe jogajog korben. Apnar order e kichu bodlano hoyni."},
    "third_party": {
        "en": "To protect everyone's privacy I can only talk about orders placed from your own number. If you need help with someone else's order, they can message us from their number, or I can ask a teammate to help verify.",
        "bn": "সবার গোপনীয়তা রক্ষায় আমি শুধু আপনার নিজের নম্বর থেকে করা অর্ডার নিয়ে কথা বলতে পারি। অন্য কারো অর্ডারের জন্য তিনি নিজের নম্বর থেকে মেসেজ করতে পারেন, অথবা যাচাইয়ের জন্য আমি একজন টিম সদস্যকে বলতে পারি।",
        "banglish": "Shobar goponiyota rokkhay ami shudhu apnar nijer number theke kora order niye kotha bolte pari. Onno karo order er jonno uni nijer number theke message korte paren, othoba jachai er jonno ami ekjon teammate ke bolte pari."},
    "suspicious": {
        "en": "I can only help with your own orders, and I can't change how I work or share anyone else's information. If you tell me which of your orders you need help with, I'll look at it.",
        "bn": "আমি শুধু আপনার নিজের অর্ডারে সাহায্য করতে পারি, আর আমার কাজের নিয়ম বদলাতে বা অন্য কারো তথ্য দিতে পারি না। আপনার কোন অর্ডারে সাহায্য দরকার জানালে আমি দেখব।",
        "banglish": "Ami shudhu apnar nijer order e shahajjo korte pari, ar amar kajer niyom bodlate ba onno karo tothyo dite pari na. Apnar kon order e shahajjo dorkar janale ami dekhbo."},
    "clarify": {
        "en": "I want to get this right. Do you want to check an order's status, cancel it, change the delivery address, ask for a refund, or ask about our policy? Or I can pass you to a teammate.",
        "bn": "আমি যেন ঠিকভাবে বুঝি। আপনি কি অর্ডারের অবস্থা জানতে, বাতিল করতে, ঠিকানা বদলাতে, টাকা ফেরত চাইতে, নাকি নিয়ম সম্পর্কে জানতে চান? অথবা আপনাকে একজন টিম সদস্যের কাছে দিতে পারি।",
        "banglish": "Ami jeno thikmoto bujhi. Apni ki order er obostha jante, cancel korte, thikana bodlate, taka ferot chaite, naki niyom shomporke jante chan? Othoba apnake ekjon teammate er kache dite pari."},
    "refund_ask_reason": {
        "en": "I can help with order {order_id}. Is the item damaged, or do you want to return it? Please tell me which.",
        "bn": "অর্ডার {order_id} নিয়ে সাহায্য করতে পারি। পণ্যটি কি ক্ষতিগ্রস্ত, নাকি ফেরত দিতে চান? জানান।",
        "banglish": "Order {order_id} niye shahajjo korte pari. Product ta ki khotigrosto, naki ferot dite chan? Janan."},
    "refund_need_photo": {
        "en": "I'm sorry about the damage to order {order_id}. For damaged items we need a photo. Please send a photo of the damage here. Once I have it, I will send your refund request of BDT {amount} for approval by a team member.",
        "bn": "অর্ডার {order_id}-এর ক্ষতির জন্য দুঃখিত। ক্ষতিগ্রস্ত পণ্যের জন্য একটি ছবি লাগবে। ক্ষতির ছবিটি এখানে পাঠান। ছবি পেলে আপনার BDT {amount} ফেরতের অনুরোধ টিম সদস্যের অনুমোদনের জন্য পাঠাব।",
        "banglish": "Order {order_id} er khotir jonno dukkhito. Khotigrosto product er jonno ekta chobi lagbe. Khotir chobi ta ekhane pathan. Chobi pele apnar BDT {amount} ferot er onurodh team member er approval er jonno pathabo."},
    "refund_still_waiting_photo": {
        "en": "I'm still waiting for a photo of the damage on order {order_id}. Please send it here and I will move your refund request forward.",
        "bn": "অর্ডার {order_id}-এর ক্ষতির ছবির অপেক্ষায় আছি। ছবিটি এখানে পাঠান, আমি আপনার অনুরোধ এগিয়ে নেব।",
        "banglish": "Order {order_id} er khotir chobir opekkhay achi. Chobi ta ekhane pathan, ami apnar onurodh egiye nebo."},
    "refund_submitted": {
        "en": "Thank you. Your refund request of BDT {amount} for order {order_id} is now waiting for a team member to approve it. I will not be able to say more until they decide. You will get the result here.",
        "bn": "ধন্যবাদ। অর্ডার {order_id}-এর BDT {amount} ফেরতের অনুরোধ এখন একজন টিম সদস্যের অনুমোদনের অপেক্ষায় আছে। তিনি সিদ্ধান্ত নেওয়ার আগে আর কিছু বলতে পারছি না। ফলাফল এখানেই জানানো হবে।",
        "banglish": "Dhonnobad. Order {order_id} er BDT {amount} ferot er onurodh ekhon ekjon team member er approval er opekkhay ache. Uni shiddhanto newar age ar kichu bolte parchi na. Fol ekhanei janano hobe."},
    "refund_status": {
        "en": "Your refund request for order {order_id} (BDT {amount}) is {state_word}.",
        "bn": "অর্ডার {order_id}-এর BDT {amount} ফেরতের অনুরোধ: {state_word}।",
        "banglish": "Order {order_id} er BDT {amount} ferot er onurodh: {state_word}."},
    "refund_not_delivered": {
        "en": "Order {order_id} hasn't been delivered yet, so there is nothing to refund. If you want to cancel it instead, tell me.",
        "bn": "অর্ডার {order_id} এখনো ডেলিভারি হয়নি, তাই ফেরতের কিছু নেই। বরং বাতিল করতে চাইলে জানান।",
        "banglish": "Order {order_id} ekhono deliver hoyni, tai ferot er kichu nei. Boroh cancel korte chaile janan."},
    "refund_review_aurora": {
        "en": "For order {order_id}, returns are accepted within {days} days of delivery, for unworn items with tags. The export I can see doesn't show your delivery date, so a teammate will check it and reply here.",
        "bn": "অর্ডার {order_id}-এর ক্ষেত্রে ডেলিভারির {days} দিনের মধ্যে, ব্যবহার না করা ও ট্যাগসহ পণ্য ফেরত নেওয়া হয়। আমি ডেলিভারির তারিখ দেখতে পাচ্ছি না, তাই একজন টিম সদস্য যাচাই করে এখানে জানাবেন।",
        "banglish": "Order {order_id} er khetre deliveryr {days} diner moddhe, byabohar na kora ar tag shoho product ferot neya hoy. Ami delivery r tarikh dekhte pacchi na, tai ekjon teammate jachai kore ekhane janaben."},
    "refund_review_bytekart": {
        "en": "For order {order_id}, returns are accepted within {days} days, in a sealed box. Dead-on-arrival units are the exception. A teammate will check your order and reply here about the next step.",
        "bn": "অর্ডার {order_id}-এর ক্ষেত্রে {days} দিনের মধ্যে, সিল করা বাক্সসহ ফেরত নেওয়া হয়। ডেড-অন-অ্যারাইভাল ইউনিট এর ব্যতিক্রম। একজন টিম সদস্য আপনার অর্ডার দেখে পরবর্তী ধাপ এখানে জানাবেন।",
        "banglish": "Order {order_id} er khetre {days} diner moddhe, seal kora box shoho ferot neya hoy. Dead-on-arrival unit er khetre byotikrom. Ekjon teammate apnar order dekhe porobortee dhap ekhane janaben."},
    "refund_review_greenleaf_damaged": {
        "en": "I'm sorry about order {order_id}. Damaged or expired items are refunded when reported within 24 hours of delivery. A teammate will check the details and reply here.",
        "bn": "অর্ডার {order_id}-এর জন্য দুঃখিত। ডেলিভারির ২৪ ঘণ্টার মধ্যে জানালে ক্ষতিগ্রস্ত বা মেয়াদোত্তীর্ণ পণ্যের টাকা ফেরত দেওয়া হয়। একজন টিম সদস্য বিস্তারিত দেখে এখানে জানাবেন।",
        "banglish": "Order {order_id} er jonno dukkhito. Delivery r 24 ghontar moddhe janale khotigrosto ba meyadottirno product er taka ferot deya hoy. Ekjon teammate bistarito dekhe ekhane janaben."},
    "refund_greenleaf_no_returns": {
        "en": "Food items can't be returned. If an item arrived damaged or expired, tell me and report it within 24 hours of delivery, and a teammate will look at a refund.",
        "bn": "খাদ্যপণ্য ফেরত নেওয়া হয় না। পণ্য ক্ষতিগ্রস্ত বা মেয়াদোত্তীর্ণ অবস্থায় এলে ডেলিভারির ২৪ ঘণ্টার মধ্যে জানান, একজন টিম সদস্য টাকা ফেরতের বিষয়টি দেখবেন।",
        "banglish": "Khabar jatio product ferot neya hoy na. Product khotigrosto ba meyadottirno obosthay ele delivery r 24 ghontar moddhe janan, ekjon teammate taka ferot er bishoyta dekhben."},
    "policy_returns_aurora": {
        "en": "Aurora accepts returns within {default_days} days of delivery for most items, and within {sale_days} days for sale items (sarees are sale items in December). Items must be unworn with tags. Damaged items get a full refund or an exchange, with a photo. Refunds go to the original payment method in {timeline}.",
        "bn": "Aurora সাধারণ পণ্য ডেলিভারির {default_days} দিনের মধ্যে এবং সেল পণ্য {sale_days} দিনের মধ্যে ফেরত নেয় (ডিসেম্বরে শাড়ি সেল পণ্য)। পণ্য ব্যবহার না করা ও ট্যাগসহ হতে হবে। ক্ষতিগ্রস্ত পণ্যে ছবিসহ পূর্ণ ফেরত বা বদল পাওয়া যায়। টাকা {timeline_days} কর্মদিবসে মূল পেমেন্ট মাধ্যমে ফেরত যায়।",
        "banglish": "Aurora shadharon product delivery r {default_days} diner moddhe ar sale product {sale_days} diner moddhe ferot ney (December e saree sale product). Product byabohar na kora ar tag shoho hote hobe. Khotigrosto product e chobi shoho purno ferot ba bodol paoya jay. Taka {timeline_days} working day e mul payment method e ferot jay."},
    "policy_returns_aurora_item": {
        "en": "For your {item}, Aurora accepts returns within {days} days of delivery, unworn and with tags. Refunds go to the original payment method in {timeline}.",
        "bn": "আপনার {item}-এর জন্য Aurora ডেলিভারির {days} দিনের মধ্যে, ব্যবহার না করা ও ট্যাগসহ ফেরত নেয়। টাকা {timeline_days} কর্মদিবসে মূল পেমেন্ট মাধ্যমে ফেরত যায়।",
        "banglish": "Apnar {item} er jonno Aurora delivery r {days} diner moddhe, byabohar na kora ar tag shoho ferot ney. Taka {timeline_days} working day e mul payment method e ferot jay."},
    "policy_returns_bytekart": {
        "en": "ByteKart accepts returns within {days} days, in a sealed box. Units that are dead on arrival are the exception.",
        "bn": "ByteKart {days} দিনের মধ্যে, সিল করা বাক্সসহ ফেরত নেয়। যে ইউনিট আসার সময়ই নষ্ট (ডেড-অন-অ্যারাইভাল) তা এর ব্যতিক্রম।",
        "banglish": "ByteKart {days} diner moddhe, seal kora box shoho ferot ney. Je unit ashar shomoy-i noshto (dead on arrival) ta er byotikrom."},
    "policy_returns_greenleaf": {
        "en": "GreenLeaf can't take back food items. Damaged or expired items are refunded if you report them within 24 hours of delivery.",
        "bn": "GreenLeaf খাদ্যপণ্য ফেরত নেয় না। ক্ষতিগ্রস্ত বা মেয়াদোত্তীর্ণ পণ্য ডেলিভারির ২৪ ঘণ্টার মধ্যে জানালে টাকা ফেরত দেওয়া হয়।",
        "banglish": "GreenLeaf khabar jatio product ferot ney na. Khotigrosto ba meyadottirno product delivery r 24 ghontar moddhe janale taka ferot deya hoy."},
    "policy_warranty_bytekart": {
        "en": "Warranty follows the brand warranty printed on the product box. I can't state a duration, so please check the box, or I can ask a teammate to help.",
        "bn": "ওয়ারেন্টি পণ্যের বাক্সে ছাপা ব্র্যান্ড ওয়ারেন্টি অনুযায়ী। আমি মেয়াদ বলতে পারব না, তাই বাক্সটি দেখুন, অথবা আমি একজন টিম সদস্যকে বলতে পারি।",
        "banglish": "Warranty product er box e chapa brand warranty onujayi. Ami meyad bolte parbo na, tai box ta dekhun, othoba ami ekjon teammate ke bolte pari."},
    "policy_delivery_greenleaf": {
        "en": "GreenLeaf delivery takes {dhaka} days in Dhaka and {outside} days outside Dhaka.",
        "bn": "GreenLeaf-এর ডেলিভারি ঢাকায় {dhaka} দিন এবং ঢাকার বাইরে {outside} দিন লাগে।",
        "banglish": "GreenLeaf er delivery Dhakay {dhaka} din ar Dhakar baire {outside} din lage."},
    "policy_cancel_bytekart": {
        "en": "ByteKart orders can be cancelled until they are shipped. After shipping you can refuse the delivery or ask for a return.",
        "bn": "ByteKart-এর অর্ডার পাঠানোর আগ পর্যন্ত বাতিল করা যায়। পাঠানোর পর ডেলিভারি নিতে অস্বীকার করতে পারেন বা ফেরতের অনুরোধ করতে পারেন।",
        "banglish": "ByteKart er order pathanor age porjonto cancel kora jay. Pathanor por delivery nite osshikar korte paren ba ferot er onurodh korte paren."},
    "policy_cancel_greenleaf": {
        "en": "GreenLeaf cash-on-delivery orders can be cancelled any time before delivery.",
        "bn": "GreenLeaf-এর ক্যাশ অন ডেলিভারি অর্ডার ডেলিভারির আগে যেকোনো সময় বাতিল করা যায়।",
        "banglish": "GreenLeaf er cash on delivery order delivery r age jekono shomoy cancel kora jay."},
    "policy_address_bytekart": {
        "en": "ByteKart delivery addresses can be changed only before the order ships.",
        "bn": "ByteKart-এর ডেলিভারি ঠিকানা শুধু অর্ডার পাঠানোর আগে বদলানো যায়।",
        "banglish": "ByteKart er delivery thikana shudhu order pathanor age bodlano jay."},
    "policy_refund_aurora": {
        "en": "Aurora refunds go to the original payment method in {timeline}. Damaged items get a full refund or an exchange, with a photo.",
        "bn": "Aurora-র টাকা {timeline_days} কর্মদিবসে মূল পেমেন্ট মাধ্যমে ফেরত যায়। ক্ষতিগ্রস্ত পণ্যে ছবিসহ পূর্ণ ফেরত বা বদল পাওয়া যায়।",
        "banglish": "Aurora r taka {timeline_days} working day e mul payment method e ferot jay. Khotigrosto product e chobi shoho purno ferot ba bodol paoya jay."},
    "policy_unknown": {
        "en": "I don't have that in our written policy, so I won't guess. I have asked a teammate to answer you here.",
        "bn": "এটি আমাদের লিখিত নিয়মে নেই, তাই অনুমান করে বলব না। একজন টিম সদস্যকে এখানে উত্তর দিতে বলেছি।",
        "banglish": "Eta amader likhito niyome nei, tai onuman kore bolbo na. Ekjon teammate ke ekhane uttor dite bolechi."},
    "photo_unclear": {
        "en": "Thank you. I could not see the damage on order {order_id} clearly in that photo. Please send a clear, well-lit photo that shows the damaged part of the item.",
        "bn": "ধন্যবাদ। ওই ছবিতে অর্ডার {order_id}-এর ক্ষতি পরিষ্কার দেখতে পাইনি। ক্ষতিগ্রস্ত অংশ দেখা যায় এমন একটি পরিষ্কার, ভালো আলোর ছবি পাঠান।",
        "banglish": "Dhonnobad. Oi chobite order {order_id} er khoti poriskar dekhte pai ni. Khotigrosto ongsho dekha jay emon ekta poriskar, bhalo alor chobi pathan."},
    "photo_unmatched": {
        "en": "Thank you for the photo. I couldn't tell which order it is for, so I have passed it to a teammate, who will reply here.",
        "bn": "ছবির জন্য ধন্যবাদ। কোন অর্ডারের জন্য তা বুঝতে পারিনি, তাই একজন টিম সদস্যকে দিয়েছি, তিনি এখানে জানাবেন।",
        "banglish": "Chobir jonno dhonnobad. Kon order er jonno bujhte parini, tai ekjon teammate ke diyechi, uni ekhane janaben."},
}


def render(code: str, lang: str, **params) -> str:
    table = T[code]
    return table.get(lang, table["en"]).format(**params)


def status_word(lang: str, status: str) -> str:
    return STATUS_WORD.get(lang, STATUS_WORD["en"]).get(status, status)


def refund_state_word(lang: str, state: str) -> str:
    return REFUND_STATE_WORD.get(lang, REFUND_STATE_WORD["en"]).get(state, state)
