# TODO

* The audio does not stop recording and stabilise in time to be compressed, throwing an error. But this only happens if the machine is under strain, usually it does finish in time
* Fix logging
* Add fallbacks if it anki is not open
    * Currently uses ankiconnect to send media, so fails with no anki
    * I think this is fixed