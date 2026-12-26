- A late review (`[review] late`, off as shipped) that was not shown all of the work no longer counts as passed. What is only named to
  the reviewer (ignored files added by force, new repositories inside this one, untracked files outside the run's folder) is named in the
  review as well, and when it may be part of the work a pass is in doubt, as in a review made at once.
- The reviewer of a late review now sees what one made at once would see: files outside the run's folder that the run says are its own or
  that git has by then, and large untracked files that changed. Of other untracked files outside the folder it gets the name only, also
  when two companies wrote the change one after the other.
